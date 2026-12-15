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

"""Unit tests for .asf.yaml website publishing"""

import os
from pathlib import Path

import pytest
import requests

import asfyaml.asfyaml
import asfyaml.dataobjects
from helpers import YamlTest

# Set .asf.yaml to debug mode
asfyaml.asfyaml.DEBUG = True

valid_staging = YamlTest(
    None,
    None,
    """
staging:
  subdir: foo
  profile: foo
  autostage: foo/*
""",
)

# Valid staging section, but invalid subdir directive
invalid_staging_subdir_slash = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "cannot start with a forward slash",
    """
staging:
  subdir: /foo
  autostage: foo/*
""",
)

# Valid staging section, but invalid profile directive
invalid_staging_bad_profile = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "Must only contain permitted DNS characters",
    """
staging:
  profile: a+b+c
  autostage: foo/*
""",
)

# Valid staging section, but invalid autostage directive
invalid_staging_bad_autostage = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "autostage parameter must be",
    """
staging:
  profile: a+b+c
  autostage: foo/bar
""",
)

# Valid staging section, but invalid unknown directive
invalid_staging_unknown_directive = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "key not in schema",
    """
staging:
  blorp: foo
  autostage: foo/bar
""",
)

# Valid publish section
valid_publish = YamlTest(
    None,
    None,
    """
publish:
  whoami: main
  subdir: foobar
  type: website
""",
)

# Valid publish, but invalid hostname
invalid_publish_hostname = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "you cannot specify .*?apache.org hostnames, they must be inferred!",
    """
publish:
  whoami: main
  subdir: foobar
  type: website
  hostname: foo.apache.org
""",
)


def test_basic_yaml(test_repo: asfyaml.dataobjects.Repository):
    print("STAGING TESTS")

    tests_to_run = (
        valid_staging,
        invalid_staging_subdir_slash,
        invalid_staging_bad_profile,
        invalid_staging_bad_autostage,
        invalid_staging_unknown_directive,
    )

    for test in tests_to_run:
        with test.ctx() as vs:
            a = asfyaml.asfyaml.ASFYamlInstance(
                repo=test_repo, committer="humbedooh", config_data=test.yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
            )
            a.environments_enabled.add("noop")
            a.run_parts()

    print("PUBLISHING TESTS")
    tests_to_run = (valid_publish, invalid_publish_hostname,)

    for test in tests_to_run:
        with test.ctx() as vs:
            a = asfyaml.asfyaml.ASFYamlInstance(
                repo=test_repo, committer="humbedooh", config_data=test.yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
            )
            a.environments_enabled.add("noop")
            a.run_parts()


def make_repo(base_path: Path, monkeypatch, name: str) -> asfyaml.dataobjects.Repository:
    """Creates a test repository named `name`, outside the private repos."""
    repo_path = base_path.joinpath(f"../repos/asf/{name}.git")
    os.makedirs(repo_path, exist_ok=True)
    monkeypatch.setenv("PATH_INFO", f"{name}.git/git-receive-pack")
    monkeypatch.setenv("GIT_PROJECT_ROOT", str(base_path.joinpath("../repos/asf")))
    return asfyaml.dataobjects.Repository(str(repo_path))


def run_live(repo: asfyaml.dataobjects.Repository, monkeypatch, yml: str) -> list:
    """Runs .asf.yaml with noop disabled, and returns the payloads sent to pubsub instead of sending them."""
    sent = []
    monkeypatch.setattr(requests, "post", lambda url, json: sent.append(json))
    a = asfyaml.asfyaml.ASFYamlInstance(
        repo=repo, committer="humbedooh", config_data=yml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
    )
    a.run_parts()
    return sent


@pytest.mark.parametrize(
    "name, mail_hostname, website_hostname, publish_project, staging_project",
    [
        # Usual repositories: the website of the project
        ("logging-log4j2", "logging.apache.org", "logging.apache.org", "logging", "logging"),
        ("whimsy-website", "whimsical.apache.org", "whimsical.apache.org", "whimsy", "whimsy"),
        # Repositories with their own website
        ("logging-flume", "logging.apache.org", "flume.apache.org", "flume", "flume"),
        ("logging-flume-kafka", "logging.apache.org", "flume.apache.org", "flume", "flume"),
        ("comdev-events-site", "community.apache.org", "events.apache.org", "events", "events"),
        ("httpd", "httpd.apache.org", "documentation.httpd.apache.org", "documentation.httpd", "documentation-httpd"),
    ],
)
def test_website_hostname(
    base_path: Path, monkeypatch, capsys, name, mail_hostname, website_hostname, publish_project, staging_project
):
    repo = make_repo(base_path, monkeypatch, name)
    assert repo.mail_hostname == mail_hostname
    assert repo.website_hostname == website_hostname

    # Publishes to the repository hostname by default
    (payload,) = run_live(repo, monkeypatch, "publish:\n  whoami: main\n  subdir: content/2.x\n")
    assert payload["publish"]["target"] == website_hostname
    assert payload["publish"]["project"] == publish_project
    assert f"Publishing contents at https://{website_hostname}/" in capsys.readouterr().out

    # Stages to its own staging site
    (payload,) = run_live(repo, monkeypatch, "staging:\n  profile: foo\n  subdir: content/2.x\n")
    assert payload["staging"]["project"] == staging_project
    assert f"Staging contents at https://{staging_project}-foo.staged.apache.org" in capsys.readouterr().out


@pytest.mark.parametrize(
    "name, hostname, valid",
    [
        ("logging-flume-kafka", "flume.apache.org", True),  # the hostname of the repository
        ("logging-flume-kafka", "logging.apache.org", True),  # the hostname of the project
        ("logging-flume-kafka", "events.apache.org", False),  # the hostname of another repository
        ("logging-flume-kafka", "foo.apache.org", False),
        ("logging-log4j2", "flume.apache.org", False),  # another repository of the same project
        ("logging-log4j2", "www.example.com", True),
    ],
)
def test_publish_hostname(base_path: Path, monkeypatch, name, hostname, valid):
    repo = make_repo(base_path, monkeypatch, name)
    test = YamlTest(
        None if valid else asfyaml.asfyaml.ASFYAMLException,
        None if valid else "you cannot specify .*?apache.org hostnames, they must be inferred!",
        f"publish:\n  whoami: main\n  hostname: {hostname}\n",
    )
    with test.ctx():
        (payload,) = run_live(repo, monkeypatch, test.yaml)
        assert payload["publish"]["target"] == hostname
        # The project only changes for other *.apache.org hosts
        assert payload["publish"]["project"] == ("logging" if not hostname.startswith("flume.") else "flume")
