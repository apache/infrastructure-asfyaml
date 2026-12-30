# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements.  See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership.  The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License.  You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied.  See the License for the
# specific language governing permissions and limitations
# under the License.

import json
import time
from urllib.parse import urlparse

import requests
import strictyaml
from defusedxml.ElementTree import ParseError, fromstring

from asfyaml.asfyaml import ASFYamlFeature

# DOAP / RDF / ASF-extension XML namespaces, as used in ASF project DOAP files.
_DOAP_NS = "{http://usefulinc.com/ns/doap#}"
_RDF_NS = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
_ASFEXT_NS = "{http://projects.apache.org/ns/asfext#}"

# Path to the ATR client config, rendered onto the box by puppet (eyaml).
# Expected JSON shape: {"url": "https://atr.example", "token": "<system-pat>"}
ATR_CONFIG_PATH = "/x1/gitbox/auth/atr.json"

# ATR mints system JWTs against a fixed service identity, so the uid we send at exchange
# time must match its SYSTEM_SERVICE_UID — it comes back as the subject of the JWT.
_ATR_SYSTEM_UID = "system"

# ATR hands back a 5xx while it's restarting or momentarily overloaded. Those are
# transient, so rather than bounce the push over one, give ATR a few moments and try
# again before giving up. Deliberately short: this runs synchronously inside the git
# hook, so we can't sit here for minutes waiting on it.
_ATR_RETRY_STATUSES = frozenset({502, 503, 504})
_ATR_RETRY_ATTEMPTS = 4
_ATR_RETRY_BACKOFF_SECONDS = 5

# A redeploy can also surface as a plain 500 rather than one of the codes above. While the
# backend restarts, the reverse proxy in front of it can't finish the SSL handshake upstream
# and serves its own "500 Proxy Error" HTML page. That's the same transient restart wearing a
# different status, so a 500 carrying this signature is retryable too — but only that shape: a
# genuine ATR 500 comes back as JSON and still bounces, so we don't hammer real errors.
_ATR_PROXY_ERROR_MARKERS = ("Proxy Error", "Error during SSL Handshake")

_METADATA_SCHEMA = strictyaml.Map(
    {
        # The ATR project key and its owning committee. Both required.
        "key": strictyaml.Str(),
        "committee": strictyaml.Str(),
        # When set, the project fields are sourced from this DOAP file (downloaded
        # at run time) instead of the keys below — `key` and `committee` are still required.
        strictyaml.Optional("doap"): strictyaml.Str(),
        strictyaml.Optional("name"): strictyaml.Str(),
        strictyaml.Optional("description"): strictyaml.Str(),
        strictyaml.Optional("short_description"): strictyaml.Str(),
        strictyaml.Optional("homepage"): strictyaml.Str(),
        strictyaml.Optional("lifecycle_page"): strictyaml.Str(),
        strictyaml.Optional("download_page"): strictyaml.Str(),
        strictyaml.Optional("bug_database"): strictyaml.Str(),
        strictyaml.Optional("mailing_lists"): strictyaml.Str(),
        # Security fields. ATR checks the values: the contact must be security@apache.org
        # or security@<committee>.apache.org, and the two links must be URLs.
        strictyaml.Optional("security_contact"): strictyaml.Str(),
        strictyaml.Optional("threat_model_link"): strictyaml.Str(),
        strictyaml.Optional("threat_model_src_link"): strictyaml.Str(),
        strictyaml.Optional("repositories"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("standards"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("categories"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("programming_languages"): strictyaml.Seq(strictyaml.Str()),
        # Version scheme. Changing any of these makes ATR reassign existing releases to
        # whichever cycle their version string now maps to. A calver project describes its
        # cycles with calver_format and ATR compiles cycle_match from it; everything else
        # sets cycle_match directly.
        strictyaml.Optional("version_method"): strictyaml.Enum(["simple", "semver", "calver"]),
        strictyaml.Optional("version_pattern"): strictyaml.Str(),
        strictyaml.Optional("cycle_match"): strictyaml.Str(),
        strictyaml.Optional("calver_format"): strictyaml.Str(),
        strictyaml.Optional("branch_template"): strictyaml.Str(),
    }
)

# Fields with no DOAP equivalent, so a project that takes the rest from a DOAP file
# still authors these here.
_NON_DOAP_FIELDS = frozenset(
    {
        "lifecycle_page",
        "security_contact",
        "threat_model_link",
        "threat_model_src_link",
        "version_method",
        "version_pattern",
        "cycle_match",
        "calver_format",
        "branch_template",
    }
)

# Email recipients for a policy action.
_RECIPIENTS_SCHEMA = strictyaml.Map(
    {
        strictyaml.Optional("to"): strictyaml.Str(),
        strictyaml.Optional("cc"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("bcc"): strictyaml.Seq(strictyaml.Str()),
    }
)

# Added to a vote result email, which has no "to" of its own
_RESULT_RECIPIENTS_SCHEMA = strictyaml.Map(
    {
        strictyaml.Optional("cc"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("bcc"): strictyaml.Seq(strictyaml.Str()),
    }
)

# Release policy, mirroring ATR's PolicyArgsBase. All fields optional.
_POLICY_SCHEMA = strictyaml.Map(
    {
        strictyaml.Optional("announce_release_subject"): strictyaml.Str(),
        strictyaml.Optional("announce_release_template"): strictyaml.Str(),
        strictyaml.Optional("announce_release_template_url"): strictyaml.Str(),
        # ATR only acts on this once the project has a cycle_match to find the prior release by
        strictyaml.Optional("auto_archive_prior_release"): strictyaml.Bool(),
        strictyaml.Optional("binary_artifact_paths"): strictyaml.Seq(strictyaml.Str()),
        # Subdirectory the release is published under, as a per-release template that may
        # use {{PROJECT_KEY}}/{{VERSION}}. ATR checks it resolves to a valid relative path.
        strictyaml.Optional("download_path_suffix"): strictyaml.Str(),
        strictyaml.Optional("file_tag_mappings"): strictyaml.MapPattern(
            strictyaml.Str(), strictyaml.Seq(strictyaml.Str())
        ),
        # The trusted publishing settings are still accepted by the schema, so files that
        # carry them keep validating, but they are never sent to ATR: see _TP_FIELDS below.
        strictyaml.Optional("github_compose_workflow_path"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("github_finish_workflow_path"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("github_repository_branch"): strictyaml.Str(),
        strictyaml.Optional("github_repository_name"): strictyaml.Str(),
        strictyaml.Optional("github_vote_workflow_path"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("license_check_mode"): strictyaml.Enum(["RAT", "Lightweight", "Pre-checked"]),
        strictyaml.Optional("vote_recipients"): _RECIPIENTS_SCHEMA,
        strictyaml.Optional("announce_recipients"): _RECIPIENTS_SCHEMA,
        strictyaml.Optional("vote_result_recipients"): _RESULT_RECIPIENTS_SCHEMA,
        strictyaml.Optional("min_hours"): strictyaml.Int(),
        strictyaml.Optional("release_checklist"): strictyaml.Str(),
        strictyaml.Optional("require_version_in_filenames"): strictyaml.Bool(),
        strictyaml.Optional("source_artifact_paths"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("source_excludes_lightweight"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("source_excludes_rat"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("rat_excludes_url"): strictyaml.Str(),
        strictyaml.Optional("start_vote_subject"): strictyaml.Str(),
        strictyaml.Optional("start_vote_template"): strictyaml.Str(),
        strictyaml.Optional("start_vote_template_url"): strictyaml.Str(),
        strictyaml.Optional("finish_vote_subject"): strictyaml.Str(),
        strictyaml.Optional("finish_vote_template"): strictyaml.Str(),
        strictyaml.Optional("finish_vote_template_url"): strictyaml.Str(),
        strictyaml.Optional("vote_comment_template"): strictyaml.Str(),
        strictyaml.Optional("vote_comment_template_url"): strictyaml.Str(),
        strictyaml.Optional("vote_mode"): strictyaml.Enum(["email"]),
    }
)

# Release settings for one cycle of a project, such as its 10.1 line. A cycle takes the policy
# keys that ATR lets a cycle set, and the rest apply to every cycle. A blank value is allowed
# where the project has one: [] for a list, {} for recipients and "" for text.
_CYCLE_SCHEMA = strictyaml.Map(
    {
        strictyaml.Optional("announce_release_subject"): strictyaml.Str(),
        strictyaml.Optional("announce_release_template"): strictyaml.Str(),
        strictyaml.Optional("announce_release_template_url"): strictyaml.Str(),
        strictyaml.Optional("auto_archive_prior_release"): strictyaml.Bool(),
        strictyaml.Optional("download_path_suffix"): strictyaml.Str(),
        strictyaml.Optional("license_check_mode"): strictyaml.Enum(["RAT", "Lightweight", "Pre-checked"]),
        strictyaml.Optional("vote_recipients"): _RECIPIENTS_SCHEMA,
        strictyaml.Optional("announce_recipients"): _RECIPIENTS_SCHEMA,
        strictyaml.Optional("vote_result_recipients"): _RESULT_RECIPIENTS_SCHEMA,
        strictyaml.Optional("min_hours"): strictyaml.Int(),
        strictyaml.Optional("release_checklist"): strictyaml.Str(),
        strictyaml.Optional("source_excludes_lightweight"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("source_excludes_rat"): strictyaml.Seq(strictyaml.Str()),
        strictyaml.Optional("rat_excludes_url"): strictyaml.Str(),
        strictyaml.Optional("start_vote_subject"): strictyaml.Str(),
        strictyaml.Optional("start_vote_template"): strictyaml.Str(),
        strictyaml.Optional("start_vote_template_url"): strictyaml.Str(),
        strictyaml.Optional("finish_vote_subject"): strictyaml.Str(),
        strictyaml.Optional("finish_vote_template"): strictyaml.Str(),
        strictyaml.Optional("finish_vote_template_url"): strictyaml.Str(),
        strictyaml.Optional("vote_comment_template"): strictyaml.Str(),
        strictyaml.Optional("vote_comment_template_url"): strictyaml.Str(),
    }
)

# Keyed by the text of the cycle, which is what the project's cycle_match captures from a version
_CYCLES_SCHEMA = strictyaml.MapPattern(strictyaml.Str(), _CYCLE_SCHEMA)

# The trusted publishing settings: the repository, branch and workflow files that may upload
# to ATR on the project's behalf. A workflow registered that way acts in ATR as the PMC with
# no login or MFA behind it, which makes these a credential, and a file anyone with push
# access can change is no place to keep one. They are configured in ATR itself, behind a
# login, so they are dropped from the payload here rather than sent. The schema still
# accepts them so that files written before this keep validating; ATR leaves whatever it
# already holds for them untouched, in merge and full mode alike.
# See tooling-trusted-releases#1777.
_TP_FIELDS = frozenset(
    {
        "github_repository_name",
        "github_repository_branch",
        "github_compose_workflow_path",
        "github_vote_workflow_path",
        "github_finish_workflow_path",
    }
)

_FEATURES_SCHEMA = strictyaml.Map(
    {
        strictyaml.Optional("atr_sync"): strictyaml.Bool(),
        # merge (the default) updates only the fields this file sets; full also resets
        # every field the file leaves out to its ATR default
        strictyaml.Optional("atr_sync_mode"): strictyaml.Enum(["merge", "full"]),
    }
)

# The packages ATR looks for on third-party platforms for each release. Packages that share
# a platform, namespace and version go under one entry. ATR validates the namespace and the
# version, which may use {{VERSION}}, {{MAJOR_VERSION}} and {{PROJECT_KEY}}.
_DISTRIBUTIONS_SCHEMA = strictyaml.Seq(
    strictyaml.Map(
        {
            "platform": strictyaml.Enum(["artifact_hub", "docker_hub", "maven", "npm", "npm_scoped", "pypi"]),
            strictyaml.Optional("owner_namespace"): strictyaml.Str(),
            "packages": strictyaml.Seq(strictyaml.Str()),
            strictyaml.Optional("version"): strictyaml.Str(),
        }
    )
)


class ASFATRFeature(ASFYamlFeature, name="project", env="production", priority=5):
    """Push project metadata from .asf.yaml to the Apache Trusted Releases (ATR) platform."""

    schema = strictyaml.Map(
        {
            "metadata": _METADATA_SCHEMA,
            strictyaml.Optional("policy"): _POLICY_SCHEMA,
            strictyaml.Optional("cycles"): _CYCLES_SCHEMA,
            strictyaml.Optional("distributions"): _DISTRIBUTIONS_SCHEMA,
            strictyaml.Optional("features"): _FEATURES_SCHEMA,
        }
    )

    def run(self):
        """
        Sync project metadata to ATR. Sample entry:
            project:
              metadata:
                key: tooling-test    # required; ATR project key
                committee: tooling   # required; repo must be named <committee>-xxx
                name: Apache Foo
                homepage: https://foo.apache.org/
                security_contact: security@apache.org   # or security@<committee>.apache.org
                threat_model_link: https://foo.apache.org/security/threat-model
                threat_model_src_link: https://github.com/apache/foo/blob/main/THREATS.md
                version_method: calver      # simple (default), semver or calver
                calver_format: "(YY.MM).N"  # calver only; ATR compiles cycle_match from it
                # ...or, instead of the fields above, point at a DOAP file. The ATR-only
                # fields (security, threat model, version scheme) can still sit alongside it:
                doap: https://foo.apache.org/doap.rdf
              policy:
                vote_recipients:
                  to: private@foo.apache.org
                download_path_suffix: "{{PROJECT_KEY}}/{{VERSION}}"   # subdir releases land under
                # Email templates can come from a URL instead of inline text. ATR fetches it each
                # time it shows the email form; use it in place of the matching *_template field.
                start_vote_template_url: https://raw.githubusercontent.com/apache/foo/main/.atr/start-vote.txt
              cycles:                # settings for one cycle, where they differ from the policy
                "10.1":
                  min_hours: 120
              distributions:         # packages ATR looks for on other platforms for each release
                - platform: maven
                  owner_namespace: org.apache.foo
                  packages:
                    - foo-core
                    - foo-api
              features:
                atr_sync: true       # set false to opt out of syncing
                atr_sync_mode: full  # merge (default) updates only the fields set here; full resets the rest
        """
        # Only sync from the default branch — metadata is repo-wide, not per-branch.
        if self.instance.branch != self.repository.default_branch:
            return

        # `features.atr_sync: false` is an explicit opt-out without removing the block.
        features = self.yaml.get("features") or {}
        if features.get("atr_sync") is False:
            return

        metadata = dict(self.yaml.get("metadata") or {})
        # `key` and `committee` are authored inside metadata but map to top-level ATR API
        # fields, so pop them before forwarding the rest as the project payload.
        project_key = metadata.pop("key")
        committee_key = metadata.pop("committee")
        # Guard against a repo configuring another project's committee: the committee must
        # match the start of the repository name (e.g. tooling-trusted-releases -> tooling).
        repo_name = self.repository.name
        if repo_name != committee_key and not repo_name.startswith(f"{committee_key}-"):
            raise Exception(f"committee '{committee_key}' does not match repository name '{repo_name}'")
        # A DOAP file, if given, is the authoritative source for the project fields it can
        # express. The ATR-only fields, which DOAP has no vocabulary for, stay as authored.
        doap_url = metadata.pop("doap", None)
        if doap_url:
            local = {key: value for key, value in metadata.items() if key in _NON_DOAP_FIELDS}
            metadata = _parse_doap(doap_url) | local
        payload = {
            "project_key": project_key,
            "committee_key": committee_key,
            "project": metadata,
        }
        policy = self.yaml.get("policy")
        if policy:
            policy = dict(policy)
            ignored = sorted(_TP_FIELDS & set(policy))
            if ignored:
                print(
                    f"[project] Ignoring {', '.join(ignored)}: trusted publishing is configured in ATR, "
                    "not in .asf.yaml, so these are not sent and ATR keeps what it already holds"
                )
                for key in ignored:
                    del policy[key]
        if policy:
            payload["policy"] = policy
        # Only forwarded when authored, so ATR's own default (merge) applies otherwise
        sync_mode = features.get("atr_sync_mode")
        if sync_mode:
            payload["sync_mode"] = sync_mode
        # ATR replaces every cycle's settings with the ones sent, and leaves them alone when none
        # are sent. So a file in full mode that has none sends an empty block, to clear them
        cycles = self.yaml.get("cycles")
        if cycles is not None:
            payload["cycles"] = {cycle: dict(settings) for cycle, settings in cycles.items()}
        elif sync_mode == "full":
            payload["cycles"] = {}
        # ATR replaces its whole list with the one sent, and leaves it alone when none is sent.
        # So a file in full mode that lists none sends an empty list, to clear it
        distributions = self.yaml.get("distributions")
        if distributions is not None:
            payload["distributions"] = [dict(entry) for entry in distributions]
        elif sync_mode == "full":
            payload["distributions"] = []

        if self.noop("atr"):
            print(json.dumps(payload, indent=2))
            return

        config = _load_config(ATR_CONFIG_PATH)
        base_url = "https://releases.apache.org"
        jwt = _exchange_token_for_jwt(base_url, config["token"])
        url = f"{base_url}/api/project/config"
        headers = {
            "Authorization": f"Bearer {jwt}",
            "Content-Type": "application/json",
        }
        print(f"[project] POST {url} for project {project_key}")
        resp = _post_with_retry(url, json=payload, headers=headers, timeout=30)
        if not resp.ok:
            # Surface the API's error body — it's the most useful thing to put in the bounce email.
            raise Exception(f"ATR API call failed ({resp.status_code}): {resp.text}")
        print(f"[project] ok: {resp.text}")


def _load_config(path: str) -> dict:
    with open(path) as fh:
        config = json.load(fh)
    for required in ("url", "token"):
        if required not in config:
            raise Exception(f"ATR config at {path} is missing required key '{required}'")
    return config


def _post_with_retry(url: str, **kwargs):
    """POST to ATR, retrying the transient 5xx codes it returns while it's unavailable.

    Returns the final response either way — the caller still checks resp.ok, so a real
    4xx (or a 5xx that never clears within our budget) bounces exactly as before, just
    after we've given ATR a chance to come back.
    """
    for attempt in range(1, _ATR_RETRY_ATTEMPTS + 1):
        resp = requests.post(url, **kwargs)
        if not _is_transient(resp) or attempt == _ATR_RETRY_ATTEMPTS:
            return resp
        print(
            f"[project] ATR returned {resp.status_code}, retrying in {_ATR_RETRY_BACKOFF_SECONDS}s "
            f"(attempt {attempt}/{_ATR_RETRY_ATTEMPTS})"
        )
        time.sleep(_ATR_RETRY_BACKOFF_SECONDS)


def _is_transient(resp) -> bool:
    """Whether a failed response looks like a restart blip worth another attempt.

    The 5xx codes ATR emits while restarting are always retryable. A 500 is retryable only
    when it's the fronting proxy's SSL-handshake error page — the shape a redeploy produces
    while the backend has no TLS listener yet. A real ATR 500 comes back as JSON, so it has
    neither the proxy markers nor an HTML content type, and bounces exactly as before.
    """
    if resp.status_code in _ATR_RETRY_STATUSES:
        return True
    if resp.status_code == 500 and "json" not in resp.headers.get("Content-Type", "").lower():
        return any(marker in resp.text for marker in _ATR_PROXY_ERROR_MARKERS)
    return False


def _exchange_token_for_jwt(base_url: str, token: str) -> str:
    """Swap the configured system PAT for a short-lived ATR JWT.

    /project/config is gated to system bearer tokens, and ATR issues those JWTs via
    /api/jwt/create.
    """
    resp = _post_with_retry(
        f"{base_url}/api/jwt/create",
        json={"asfuid": _ATR_SYSTEM_UID, "pat": token},
        timeout=30,
    )
    if not resp.ok:
        raise Exception(f"ATR token exchange failed ({resp.status_code}): {resp.text}")
    jwt = resp.json().get("jwt")
    if not jwt:
        raise Exception(f"ATR token exchange returned no JWT: {resp.text}")
    return jwt


def _doap_text(parent, tag):
    """Inner text of the first `tag` child, stripped, or None."""
    el = parent.find(f"{_DOAP_NS}{tag}")
    if el is not None and el.text and el.text.strip():
        return el.text.strip()
    return None


def _doap_resource(parent, tag):
    """rdf:resource attribute of the first `tag` child, or None."""
    el = parent.find(f"{_DOAP_NS}{tag}")
    if el is not None:
        return el.get(f"{_RDF_NS}resource")
    return None


def _validate_doap_url(url: str) -> None:
    """Restrict DOAP fetches to trusted public hosts, to guard against SSRF.

    The URL is operator-supplied via .asf.yaml and fetched from ASF infrastructure,
    so only https URLs on apache.org (or its subdomains) and raw.githubusercontent.com/apache
    are permitted. (github.com is excluded as it redirects, and redirects are not followed.)
    """
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise Exception(f"DOAP URL must use https: {url}")
    host = (parsed.hostname or "").lower().rstrip(".")
    if host == "apache.org" or host.endswith(".apache.org"):
        return
    if host == "raw.githubusercontent.com" and (parsed.path == "/apache" or parsed.path.startswith("/apache/")):
        return
    raise Exception(f"DOAP URL host not allowed: {url} (must be an apache.org or raw.githubusercontent.com/apache URL)")


def _parse_doap(url: str) -> dict:
    """Download an ASF DOAP file and map it onto the project metadata payload."""
    _validate_doap_url(url)
    # Don't follow redirects: a redirect could hop off an allowed host (SSRF), and the
    # validation above only vetted the URL we were given.
    resp = requests.get(url, timeout=30, allow_redirects=False)
    if resp.is_redirect:
        raise Exception(
            f"DOAP URL {url} returned a redirect ({resp.status_code}); point at the final https URL instead"
        )
    if not resp.ok:
        raise Exception(f"Could not download DOAP file from {url} ({resp.status_code})")
    return _doap_metadata(resp.content, url)


def _doap_metadata(content: bytes, source: str = "DOAP file") -> dict:
    """Map DOAP XML content onto the project metadata payload.

    Field mapping mirrors what ATR itself derives from DOAP (see ATR's
    datasources/apache.py). Only fields present in the DOAP file are included.
    """
    try:
        root = fromstring(content)
    except ParseError as e:
        raise Exception(f"Could not parse {source}: {e}")

    project = root.find(f"{_DOAP_NS}Project")
    if project is None:
        raise Exception(f"No doap:Project element found in {source}")

    metadata: dict = {}
    for key, tag in (
        ("name", "name"),
        ("description", "description"),
        ("short_description", "shortdesc"),
    ):
        value = _doap_text(project, tag)
        if value:
            metadata[key] = value
    for key, tag in (
        ("homepage", "homepage"),
        ("download_page", "download-page"),
        ("bug_database", "bug-database"),
        ("mailing_lists", "mailing-list"),
    ):
        value = _doap_resource(project, tag)
        if value:
            metadata[key] = value

    languages = [
        el.text.strip() for el in project.findall(f"{_DOAP_NS}programming-language") if el.text and el.text.strip()
    ]
    if languages:
        metadata["programming_languages"] = languages

    # Categories are rdf:resource URLs like .../category/build-management; keep the trailing label.
    categories = [
        res.rstrip("/").rsplit("/", 1)[-1]
        for el in project.findall(f"{_DOAP_NS}category")
        if (res := el.get(f"{_RDF_NS}resource") or (el.text or "").strip())
    ]
    if categories:
        metadata["categories"] = categories

    # Repositories are nested as <repository><GitRepository><location rdf:resource=.../></...>.
    repositories = [
        location
        for repository in project.findall(f"{_DOAP_NS}repository")
        for vcs in repository
        if (location := _doap_resource(vcs, "location"))
    ]
    if repositories:
        metadata["repositories"] = repositories

    # Implemented standards live under asfext:implements/asfext:Standard/asfext:url.
    standards = []
    for implements in project.findall(f"{_ASFEXT_NS}implements"):
        standard = implements.find(f"{_ASFEXT_NS}Standard")
        if standard is None:
            continue
        url_el = standard.find(f"{_ASFEXT_NS}url")
        if url_el is not None:
            value = url_el.get(f"{_RDF_NS}resource") or (url_el.text or "").strip()
            if value:
                standards.append(value)
    if standards:
        metadata["standards"] = standards

    return metadata
