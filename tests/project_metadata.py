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

"""Unit tests for the .asf.yaml `project` (ATR metadata) feature"""

import json

import pytest

import asfyaml.asfyaml
import asfyaml.dataobjects
from asfyaml.feature.project import (
    _doap_metadata,
    _exchange_token_for_jwt,
    _is_transient,
    _parse_doap,
    _post_with_retry,
    _validate_doap_url,
)
from helpers import YamlTest

# The ATR project's own description, reused across the DOAP fixture and assertions.
ATR_DESCRIPTION = (
    "ATR is a platform through which committees of Apache Software Foundation (ASF) projects can make "
    'official ASF software releases. Official ASF releases are endorsed as an "act of the Foundation". '
    "It is therefore important that the foundation - its board, members, committees, and contributors - "
    "and the general public can have confidence in the releases."
)

# A DOAP file for the ATR project, covering every field we map. DOAP has no
# equivalent of lifecycle_page or committee, so those are not represented here.
SAMPLE_DOAP = f"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns="http://usefulinc.com/ns/doap#"
         xmlns:asfext="http://projects.apache.org/ns/asfext#">
  <Project rdf:about="https://tooling.apache.org/trusted-releases.html">
    <name>Apache Trusted Releases</name>
    <shortdesc>A platform for making official ASF software releases.</shortdesc>
    <description>{ATR_DESCRIPTION}</description>
    <homepage rdf:resource="https://tooling.apache.org/trusted-releases.html"/>
    <bug-database rdf:resource="https://github.com/apache/tooling-trusted-releases/issues"/>
    <download-page rdf:resource="https://github.com/apache/tooling-trusted-releases"/>
    <mailing-list rdf:resource="https://tooling.apache.org/volunteer.html"/>
    <programming-language>python</programming-language>
    <category rdf:resource="http://projects.apache.org/category/build-management"/>
    <repository>
      <GitRepository>
        <location rdf:resource="git+ssh://git@github.com:apache/tooling-trusted-releases.git"/>
        <browse rdf:resource="https://github.com/apache/tooling-trusted-releases"/>
      </GitRepository>
    </repository>
    <asfext:implements>
      <asfext:Standard>
        <asfext:title>OWASP ASVS</asfext:title>
        <asfext:url rdf:resource="https://owasp.org/www-project-application-security-verification-standard/"/>
      </asfext:Standard>
    </asfext:implements>
  </Project>
</rdf:RDF>""".encode()


valid_metadata = YamlTest(
    None,
    None,
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
        name: Apache Trusted Releases
        short_description: A platform for making official ASF software releases.
        homepage: https://tooling.apache.org/trusted-releases.html
        lifecycle_page: https://tooling.apache.org/trusted-releases.html
        download_page: https://github.com/apache/tooling-trusted-releases
        bug_database: https://github.com/apache/tooling-trusted-releases/issues
        mailing_lists: https://tooling.apache.org/volunteer.html
        repositories:
            - git+ssh://git@github.com:apache/tooling-trusted-releases.git
        standards:
            - https://owasp.org/www-project-application-security-verification-standard/
        categories:
            - build-management
        programming_languages:
            - python
""",
)

valid_metadata_with_policy = YamlTest(
    None,
    None,
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
        name: Apache Trusted Releases
    policy:
        vote_recipients:
            to: private@tooling.apache.org
            cc:
                - dev@tooling.apache.org
        announce_recipients:
            to: announce@apache.org
        vote_result_recipients:
            cc:
                - users@tooling.apache.org
""",
)

invalid_vote_result_recipient_to = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "unexpected key not in schema 'to'",
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    policy:
        vote_result_recipients:
            to: users@tooling.apache.org
""",
)

valid_metadata_with_doap = YamlTest(
    None,
    None,
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
        doap: https://tooling.apache.org/doap.rdf
""",
)

# The security fields and the download path suffix, as added to ATR.
valid_security_and_download_suffix = YamlTest(
    None,
    None,
    """
project:
    metadata:
        key: tooling
        committee: tooling
        name: Apache Tooling
        homepage: https://github.com/test
        security_contact: security@apache.org
        threat_model_link: http://test/
        threat_model_src_link: http://test/
    policy:
        download_path_suffix: tesettest
""",
)

# metadata is a required key
invalid_missing_metadata = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "required key",
    """
project:
    features:
        atr_sync: true
""",
)

# key and committee are required inside metadata
invalid_missing_key = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "required key",
    """
project:
    metadata:
        committee: tooling
        name: Apache Trusted Releases
""",
)

# unexpected key inside metadata
invalid_unknown_metadata_key = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "unexpected key not in schema 'foobar'",
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
        name: Apache Trusted Releases
        foobar: nope
""",
)

valid_full_policy = YamlTest(
    None,
    None,
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
        name: Apache Trusted Releases
    policy:
        announce_release_subject: "[ANNOUNCE] Apache Foo released"
        finish_vote_subject: "[RESULT] [VOTE] Release {{PROJECT_NAME}} {{VERSION}} {{RESOLUTION}}"
        binary_artifact_paths:
            - dist/*.jar
        file_tag_mappings:
            sources:
                - "*.tar.gz"
            binaries:
                - "*.jar"
        github_repository_branch: main
        github_vote_workflow_path:
            - .github/workflows/vote.yml
        license_check_mode: RAT
        rat_excludes_url: https://raw.githubusercontent.com/apache/example/main/.rat-excludes
        vote_recipients:
            to: private@tooling.apache.org
        min_hours: 72
        vote_mode: email
""",
)

# Each email template can be given as a URL instead of inline text
valid_template_urls = YamlTest(
    None,
    None,
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
        name: Apache Trusted Releases
    policy:
        announce_release_template_url: https://raw.githubusercontent.com/apache/example/main/.atr/announce.txt
        start_vote_template_url: https://raw.githubusercontent.com/apache/example/main/.atr/start-vote.txt
        finish_vote_template_url: https://raw.githubusercontent.com/apache/example/main/.atr/finish-vote.txt
        vote_comment_template_url: https://raw.githubusercontent.com/apache/example/main/.atr/vote-comment.txt
""",
)

# A calver project describes its cycles with a date format under metadata.
valid_calver_metadata = YamlTest(
    None,
    None,
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
        name: Apache Trusted Releases
        version_method: calver
        calver_format: "(YY.MM).N"
""",
)

# vote_mode only accepts email, because streamlined voting is set per committee in ATR
invalid_bad_vote_mode = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "when expecting one of: email",
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
        name: Apache Trusted Releases
    policy:
        vote_mode: trusted
""",
)

valid_distributions = YamlTest(
    None,
    None,
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    distributions:
        - platform: maven
          owner_namespace: org.apache.tooling
          packages:
            - core
            - api
        - platform: docker_hub
          owner_namespace: apache
          packages:
            - tooling
          version: "{{VERSION}}-jdk17"
""",
)

valid_empty_distributions = YamlTest(
    None,
    None,
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    distributions: []
""",
)

invalid_unknown_distribution_platform = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "when expecting one of: artifact_hub, docker_hub, maven, npm, npm_scoped, pypi",
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    distributions:
        - platform: crates
          packages:
            - tooling
""",
)

invalid_distribution_without_packages = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "'packages' not found",
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    distributions:
        - platform: pypi
""",
)

# unexpected key inside policy
valid_cycles = YamlTest(
    None,
    None,
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    cycles:
        10.1:
            min_hours: 120
            finish_vote_subject: "[RESULT] Apache Foo {{VERSION}} {{RESOLUTION}}"
            start_vote_template: |
                The proposed release is ready for a vote.
        "9.0":
            source_excludes_rat: []
            vote_recipients: {}
            start_vote_subject: ""
""",
)

valid_empty_cycles = YamlTest(
    None,
    None,
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    cycles: {}
""",
)

invalid_cycle_key_for_every_cycle = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "unexpected key not in schema 'binary_artifact_paths'",
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    cycles:
        10.1:
            binary_artifact_paths:
                - bin/
""",
)

invalid_unknown_policy_key = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "unexpected key not in schema 'reviewers'",
    """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
        name: Apache Trusted Releases
    policy:
        reviewers:
            to: someone@tooling.apache.org
""",
)


def test_schema_validation(test_repo: asfyaml.dataobjects.Repository):
    print("[project] Testing schema validation")
    tests_to_run = (
        valid_metadata,
        valid_metadata_with_policy,
        valid_full_policy,
        valid_calver_metadata,
        valid_template_urls,
        valid_metadata_with_doap,
        valid_security_and_download_suffix,
        valid_distributions,
        valid_empty_distributions,
        valid_cycles,
        valid_empty_cycles,
        invalid_cycle_key_for_every_cycle,
        invalid_missing_metadata,
        invalid_missing_key,
        invalid_unknown_metadata_key,
        invalid_bad_vote_mode,
        invalid_unknown_policy_key,
        invalid_vote_result_recipient_to,
        invalid_unknown_distribution_platform,
        invalid_distribution_without_packages,
    )
    for test in tests_to_run:
        with test.ctx():
            a = asfyaml.asfyaml.ASFYamlInstance(
                repo=test_repo, committer="arm", config_data=test.yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
            )
            a.environments_enabled.add("noop")
            a.no_cache = True
            a.run_parts(validate_only=True)


def test_doap_full_mapping():
    metadata = _doap_metadata(SAMPLE_DOAP)
    assert metadata == {
        "name": "Apache Trusted Releases",
        "description": ATR_DESCRIPTION,
        "short_description": "A platform for making official ASF software releases.",
        "homepage": "https://tooling.apache.org/trusted-releases.html",
        "download_page": "https://github.com/apache/tooling-trusted-releases",
        "bug_database": "https://github.com/apache/tooling-trusted-releases/issues",
        "mailing_lists": "https://tooling.apache.org/volunteer.html",
        "programming_languages": ["python"],
        "categories": ["build-management"],
        "repositories": ["git+ssh://git@github.com:apache/tooling-trusted-releases.git"],
        "standards": ["https://owasp.org/www-project-application-security-verification-standard/"],
    }


def test_doap_partial_only_includes_present_fields():
    doap = b"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns="http://usefulinc.com/ns/doap#">
  <Project>
    <name>Apache Trusted Releases</name>
    <homepage rdf:resource="https://tooling.apache.org/trusted-releases.html"/>
  </Project>
</rdf:RDF>"""
    assert _doap_metadata(doap) == {
        "name": "Apache Trusted Releases",
        "homepage": "https://tooling.apache.org/trusted-releases.html",
    }


def test_doap_collects_multiple_repos_and_standards():
    # Mirrors real DOAP files (e.g. Maven's two repos, FOP's SVN repo and many standards):
    # repositories may be Git or SVN and appear more than once, and each Standard carries
    # body/id we ignore in favour of the url.
    doap = b"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns="http://usefulinc.com/ns/doap#"
         xmlns:asfext="http://projects.apache.org/ns/asfext#">
  <Project>
    <name>Apache Example</name>
    <repository>
      <SVNRepository>
        <location rdf:resource="https://svn.apache.org/repos/asf/example/trunk/"/>
        <browse rdf:resource="https://svn.apache.org/viewvc/example/trunk/"/>
      </SVNRepository>
    </repository>
    <repository>
      <GitRepository>
        <location rdf:resource="https://gitbox.apache.org/repos/asf/example.git"/>
        <browse rdf:resource="https://github.com/apache/example"/>
      </GitRepository>
    </repository>
    <asfext:implements>
      <asfext:Standard>
        <asfext:title>Extensible Stylesheet Language (XSL-FO 1.1)</asfext:title>
        <asfext:body>W3C</asfext:body>
        <asfext:id>XSL 1.1</asfext:id>
        <asfext:url rdf:resource="http://www.w3.org/TR/xsl11/"/>
      </asfext:Standard>
    </asfext:implements>
    <asfext:implements>
      <asfext:Standard>
        <asfext:title>Portable Document Format (PDF 1.4)</asfext:title>
        <asfext:body>Adobe Systems Incorporated</asfext:body>
        <asfext:id>PDF 1.4</asfext:id>
        <asfext:url rdf:resource="https://www.adobe.com/pdf/1.4"/>
      </asfext:Standard>
    </asfext:implements>
  </Project>
</rdf:RDF>"""
    assert _doap_metadata(doap) == {
        "name": "Apache Example",
        "repositories": [
            "https://svn.apache.org/repos/asf/example/trunk/",
            "https://gitbox.apache.org/repos/asf/example.git",
        ],
        "standards": ["http://www.w3.org/TR/xsl11/", "https://www.adobe.com/pdf/1.4"],
    }


def test_doap_missing_project_element_raises():
    doap = b"""<?xml version="1.0"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns="http://usefulinc.com/ns/doap#"></rdf:RDF>"""
    with pytest.raises(Exception, match="No doap:Project element found"):
        _doap_metadata(doap)


def test_doap_malformed_xml_raises():
    with pytest.raises(Exception, match="Could not parse DOAP file"):
        _doap_metadata(b"<rdf:RDF><not closed")


def test_validate_doap_url_allows_apache_and_raw_github_apache():
    # apache.org and its subdomains, plus raw.githubusercontent.com/apache, are permitted.
    _validate_doap_url("https://tooling.apache.org/doap.rdf")
    _validate_doap_url("https://apache.org/doap.rdf")
    _validate_doap_url("https://raw.githubusercontent.com/apache/tooling-trusted-releases/main/doap.rdf")


def test_validate_doap_url_rejects_github_com():
    # github.com itself redirects to raw.githubusercontent.com, and we don't follow redirects.
    with pytest.raises(Exception, match="host not allowed"):
        _validate_doap_url("https://github.com/apache/tooling-trusted-releases/raw/main/doap.rdf")


def test_validate_doap_url_rejects_http_scheme():
    with pytest.raises(Exception, match="must use https"):
        _validate_doap_url("http://tooling.apache.org/doap.rdf")


def test_validate_doap_url_rejects_foreign_host():
    with pytest.raises(Exception, match="host not allowed"):
        _validate_doap_url("https://evil.example.com/doap.rdf")


def test_validate_doap_url_rejects_internal_metadata_endpoint():
    with pytest.raises(Exception, match="host not allowed"):
        _validate_doap_url("https://169.254.169.254/latest/meta-data/")


def test_validate_doap_url_rejects_raw_github_non_apache_org():
    with pytest.raises(Exception, match="host not allowed"):
        _validate_doap_url("https://raw.githubusercontent.com/someoneelse/project/main/doap.rdf")


def test_validate_doap_url_rejects_lookalike_host():
    # A host that merely contains apache.org must not slip through.
    with pytest.raises(Exception, match="host not allowed"):
        _validate_doap_url("https://apache.org.evil.com/doap.rdf")


def test_parse_doap_downloads_then_maps(monkeypatch):
    class FakeResponse:
        ok = True
        is_redirect = False
        content = SAMPLE_DOAP

    captured = {}

    def fake_get(url, timeout=None, allow_redirects=True):
        captured["url"] = url
        captured["timeout"] = timeout
        captured["allow_redirects"] = allow_redirects
        return FakeResponse()

    monkeypatch.setattr("asfyaml.feature.project.requests.get", fake_get)
    metadata = _parse_doap("https://tooling.apache.org/doap.rdf")
    assert captured["url"] == "https://tooling.apache.org/doap.rdf"
    assert captured["allow_redirects"] is False
    assert metadata["name"] == "Apache Trusted Releases"


def test_parse_doap_download_failure_raises(monkeypatch):
    class FakeResponse:
        ok = False
        is_redirect = False
        status_code = 404

    monkeypatch.setattr(
        "asfyaml.feature.project.requests.get", lambda url, timeout=None, allow_redirects=True: FakeResponse()
    )
    with pytest.raises(Exception, match="Could not download DOAP file"):
        _parse_doap("https://tooling.apache.org/missing.rdf")


def test_parse_doap_redirect_rejected(monkeypatch):
    class FakeResponse:
        ok = True
        is_redirect = True
        status_code = 302

    monkeypatch.setattr(
        "asfyaml.feature.project.requests.get", lambda url, timeout=None, allow_redirects=True: FakeResponse()
    )
    with pytest.raises(Exception, match="returned a redirect"):
        _parse_doap("https://tooling.apache.org/moved.rdf")


def test_parse_doap_rejects_disallowed_host_before_fetching(monkeypatch):
    def explode(*args, **kwargs):
        raise AssertionError("requests.get must not be called for a disallowed host")

    monkeypatch.setattr("asfyaml.feature.project.requests.get", explode)
    with pytest.raises(Exception, match="host not allowed"):
        _parse_doap("https://evil.example.com/doap.rdf")


def test_noop_payload_shape(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
        name: Apache Trusted Releases
        homepage: https://tooling.apache.org/trusted-releases.html
    policy:
        vote_recipients:
            to: private@tooling.apache.org
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert payload["project_key"] == "tooling-trusted-releases"
    assert payload["committee_key"] == "tooling"
    assert "key" not in payload["project"]
    assert "committee" not in payload["project"]
    assert payload["project"]["name"] == "Apache Trusted Releases"
    assert payload["policy"]["vote_recipients"]["to"] == "private@tooling.apache.org"


def test_noop_payload_drops_trusted_publishing_fields(atr_repo: asfyaml.dataobjects.Repository, capsys):
    # Trusted publishing is configured in ATR, not here. The keys still validate, so files that
    # carry them keep working, but they never reach the payload; the rest of the policy does.
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    policy:
        github_repository_name: tooling-trusted-releases
        github_repository_branch: main
        github_vote_workflow_path:
            - .github/workflows/vote.yml
        vote_recipients:
            to: private@tooling.apache.org
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert payload["policy"] == {"vote_recipients": {"to": "private@tooling.apache.org"}}
    assert "Ignoring github_repository_branch, github_repository_name, github_vote_workflow_path" in out
    assert "configured in ATR" in out


def test_noop_payload_omits_policy_when_only_trusted_publishing_fields(
    atr_repo: asfyaml.dataobjects.Repository, capsys
):
    # Once the ignored keys are gone there is nothing left to say about the policy, so the
    # payload carries no policy at all rather than an empty one.
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    policy:
        github_repository_name: tooling-trusted-releases
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert "policy" not in payload


def test_noop_payload_omits_sync_mode_unless_authored(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    features:
        atr_sync: true
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert "sync_mode" not in payload


def test_noop_payload_carries_sync_mode(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    features:
        atr_sync_mode: full
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert payload["sync_mode"] == "full"


def test_noop_payload_carries_cycles(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    cycles:
        10.1:
            min_hours: 120
            auto_archive_prior_release: false
            finish_vote_subject: "[RESULT] {{VERSION}} {{RESOLUTION}}"
            vote_recipients:
                to: dev@tooling.apache.org
            vote_result_recipients:
                bcc:
                    - private@tooling.apache.org
        "9.0":
            source_excludes_rat: []
            announce_recipients: {}
            start_vote_subject: ""
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    # A blank value reaches ATR as blank, which is how a cycle drops a value the project has
    assert payload["cycles"] == {
        "10.1": {
            "min_hours": 120,
            "auto_archive_prior_release": False,
            "finish_vote_subject": "[RESULT] {{VERSION}} {{RESOLUTION}}",
            "vote_recipients": {"to": "dev@tooling.apache.org"},
            "vote_result_recipients": {"bcc": ["private@tooling.apache.org"]},
        },
        "9.0": {"source_excludes_rat": [], "announce_recipients": {}, "start_vote_subject": ""},
    }


def test_noop_payload_omits_cycles_unless_authored(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert "cycles" not in payload


def test_noop_payload_clears_cycles_in_full_mode(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    features:
        atr_sync_mode: full
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert payload["cycles"] == {}


def test_noop_payload_carries_distributions(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    distributions:
        - platform: maven
          owner_namespace: org.apache.tooling
          packages:
            - core
            - api
        - platform: pypi
          packages:
            - tooling
          version: "{{VERSION}}.post1"
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert payload["distributions"] == [
        {"platform": "maven", "owner_namespace": "org.apache.tooling", "packages": ["core", "api"]},
        {"platform": "pypi", "packages": ["tooling"], "version": "{{VERSION}}.post1"},
    ]


def test_noop_payload_omits_distributions_unless_authored(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert "distributions" not in payload


def test_noop_payload_clears_distributions_in_full_mode(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    features:
        atr_sync_mode: full
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert payload["distributions"] == []


def test_noop_payload_carries_empty_distributions(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
    distributions: []
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert payload["distributions"] == []


def test_noop_payload_policy_types(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: tooling
        name: Apache Trusted Releases
    policy:
        min_hours: 72
        auto_archive_prior_release: true
        require_version_in_filenames: true
        license_check_mode: Pre-checked
        binary_artifact_paths:
            - dist/*.jar
        file_tag_mappings:
            sources:
                - "*.tar.gz"
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    policy = json.loads(out[out.index("{") : out.rindex("}") + 1])["policy"]
    assert policy["min_hours"] == 72  # int, not "72"
    assert policy["auto_archive_prior_release"] is True
    assert policy["require_version_in_filenames"] is True
    assert policy["license_check_mode"] == "Pre-checked"
    assert policy["binary_artifact_paths"] == ["dist/*.jar"]
    assert policy["file_tag_mappings"] == {"sources": ["*.tar.gz"]}


def test_noop_payload_carries_security_and_download_suffix(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling
        committee: tooling
        name: Apache Tooling
        security_contact: security@apache.org
        threat_model_link: http://test/
        threat_model_src_link: http://test/
    policy:
        download_path_suffix: tesettest
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    # Security fields ride along in the project block; the suffix is a policy field.
    assert payload["project"]["security_contact"] == "security@apache.org"
    assert payload["project"]["threat_model_link"] == "http://test/"
    assert payload["project"]["threat_model_src_link"] == "http://test/"
    assert payload["policy"]["download_path_suffix"] == "tesettest"


def test_noop_payload_carries_template_urls(atr_repo: asfyaml.dataobjects.Repository, capsys):
    url = "https://raw.githubusercontent.com/apache/example/main/.atr/start-vote.txt"
    yaml = f"""
project:
    metadata:
        key: tooling
        committee: tooling
        name: Apache Tooling
    policy:
        start_vote_template_url: {url}
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    policy = json.loads(out[out.index("{") : out.rindex("}") + 1])["policy"]
    assert policy["start_vote_template_url"] == url


def test_noop_payload_carries_version_scheme(atr_repo: asfyaml.dataobjects.Repository, capsys):
    yaml = """
project:
    metadata:
        key: tooling
        committee: tooling
        name: Apache Tooling
        version_method: calver
        calver_format: "(YY.MM).N"
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    project = json.loads(out[out.index("{") : out.rindex("}") + 1])["project"]
    # The version scheme rides along in the project block, alongside the DOAP-style fields.
    assert project["version_method"] == "calver"
    assert project["calver_format"] == "(YY.MM).N"


def test_noop_payload_doap_keeps_atr_only_fields(atr_repo: asfyaml.dataobjects.Repository, capsys, monkeypatch):
    class FakeResponse:
        ok = True
        is_redirect = False
        content = SAMPLE_DOAP

    monkeypatch.setattr(
        "asfyaml.feature.project.requests.get", lambda url, timeout=None, allow_redirects=True: FakeResponse()
    )
    yaml = """
project:
    metadata:
        key: tooling
        committee: tooling
        doap: https://tooling.apache.org/doap.rdf
        security_contact: security@apache.org
        version_method: calver
        calver_format: "(YY.MM).N"
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    project = json.loads(out[out.index("{") : out.rindex("}") + 1])["project"]
    # DOAP supplies the fields it can express...
    assert project["name"] == "Apache Trusted Releases"
    # ...while the ATR-only fields, which DOAP has no vocabulary for, survive from .asf.yaml.
    assert project["security_contact"] == "security@apache.org"
    assert project["version_method"] == "calver"
    assert project["calver_format"] == "(YY.MM).N"


def test_committee_matching_repo_prefix_is_accepted(atr_repo: asfyaml.dataobjects.Repository, capsys):
    # Repo "tooling-trusted-releases" accepts committee "tooling" (prefix before the hyphen).
    yaml = """
project:
    metadata:
        key: tooling-test
        committee: tooling
        name: Apache Trusted Releases
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    a.run_parts()

    out = capsys.readouterr().out
    payload = json.loads(out[out.index("{") : out.rindex("}") + 1])
    assert payload["project_key"] == "tooling-test"
    assert payload["committee_key"] == "tooling"


def test_exchange_token_for_jwt_posts_system_pat(monkeypatch):
    # The config holds a system PAT; ATR swaps it for a JWT at /api/jwt/create.
    captured = {}

    class FakeResponse:
        ok = True
        status_code = 200

        @staticmethod
        def json():
            return {"asfuid": "system", "jwt": "a-short-lived-jwt"}

    def fake_post(url, json=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        return FakeResponse()

    monkeypatch.setattr("asfyaml.feature.project.requests.post", fake_post)
    jwt = _exchange_token_for_jwt("https://atr.example", "the-system-pat")
    assert jwt == "a-short-lived-jwt"
    assert captured["url"] == "https://atr.example/api/jwt/create"
    assert captured["json"] == {"asfuid": "system", "pat": "the-system-pat"}


def test_exchange_token_for_jwt_failure_raises(monkeypatch):
    class FakeResponse:
        ok = False
        status_code = 401
        text = "unauthorized"

    monkeypatch.setattr("asfyaml.feature.project.requests.post", lambda url, json=None, timeout=None: FakeResponse())
    with pytest.raises(Exception, match="ATR token exchange failed"):
        _exchange_token_for_jwt("https://atr.example", "bad-pat")


def test_exchange_token_for_jwt_missing_jwt_raises(monkeypatch):
    class FakeResponse:
        ok = True
        status_code = 200
        text = '{"asfuid": "system"}'

        @staticmethod
        def json():
            return {"asfuid": "system"}

    monkeypatch.setattr("asfyaml.feature.project.requests.post", lambda url, json=None, timeout=None: FakeResponse())
    with pytest.raises(Exception, match="returned no JWT"):
        _exchange_token_for_jwt("https://atr.example", "the-system-pat")


class _FakeResp:
    """Minimal stand-in for a requests.Response, enough for the retry helpers."""

    def __init__(self, status_code, *, text="", content_type=""):
        self.status_code = status_code
        self.text = text
        self.headers = {"Content-Type": content_type} if content_type else {}
        self.ok = status_code < 400


# A redeploy's proxy 500: httpd's SSL-handshake error page while the backend has no TLS listener.
_PROXY_500 = _FakeResp(
    500,
    text=(
        "<html><head><title>500 Proxy Error</title></head>"
        "<body><h1>Proxy Error</h1>Error during SSL Handshake with remote server</body></html>"
    ),
    content_type="text/html; charset=iso-8859-1",
)


def test_is_transient_classification():
    # The 5xx codes ATR emits while restarting, plus the proxy's SSL-handshake 500, are transient.
    assert _is_transient(_FakeResp(503, text="unavailable")) is True
    assert _is_transient(_FakeResp(502, text="bad gateway")) is True
    assert _is_transient(_PROXY_500) is True
    # A genuine ATR 500 comes back as JSON, and a 4xx is a real rejection — neither is retried.
    assert _is_transient(_FakeResp(500, text='{"error": "boom"}', content_type="application/json")) is False
    assert _is_transient(_FakeResp(500, text="mystery html", content_type="text/html")) is False
    assert _is_transient(_FakeResp(400, text="bad request")) is False


def _sequence_poster(monkeypatch, responses):
    """Wire requests.post to hand back `responses` in order, and skip the real backoff sleeps."""
    calls = {"n": 0}

    def fake_post(url, **kwargs):
        resp = responses[calls["n"]]
        calls["n"] += 1
        return resp

    monkeypatch.setattr("asfyaml.feature.project.requests.post", fake_post)
    monkeypatch.setattr("asfyaml.feature.project.time.sleep", lambda _s: None)
    return calls


def test_post_with_retry_recovers_from_proxy_500(monkeypatch):
    # The redeploy's proxy 500 clears once the backend is back, so the retry gets through.
    ok = _FakeResp(200, text='{"success": true}', content_type="application/json")
    calls = _sequence_poster(monkeypatch, [_PROXY_500, ok])
    resp = _post_with_retry("https://atr.example/api/jwt/create")
    assert resp.status_code == 200
    assert calls["n"] == 2  # bounced off the proxy 500, then succeeded


def test_post_with_retry_recovers_from_503(monkeypatch):
    ok = _FakeResp(200, text="ok", content_type="application/json")
    calls = _sequence_poster(monkeypatch, [_FakeResp(503, text="unavailable"), ok])
    resp = _post_with_retry("https://atr.example/api/jwt/create")
    assert resp.status_code == 200
    assert calls["n"] == 2


def test_post_with_retry_bounces_atr_json_500_immediately(monkeypatch):
    # A real ATR 500 isn't a restart blip; it should fail on the first try, not burn the budget.
    calls = _sequence_poster(
        monkeypatch,
        [_FakeResp(500, text='{"error": "boom"}', content_type="application/json")],
    )
    resp = _post_with_retry("https://atr.example/api/project/config")
    assert resp.status_code == 500
    assert calls["n"] == 1  # no retry


def test_committee_not_matching_repo_is_rejected(atr_repo: asfyaml.dataobjects.Repository):
    yaml = """
project:
    metadata:
        key: tooling-trusted-releases
        committee: whimsy
        name: Apache Trusted Releases
"""
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=atr_repo, committer="arm", config_data=yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.environments_enabled.add("noop")
    a.no_cache = True
    with pytest.raises(asfyaml.asfyaml.ASFYAMLException, match="does not match repository name"):
        a.run_parts()
