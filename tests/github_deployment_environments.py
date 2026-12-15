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

"""Unit tests for .asf.yaml GitHub Deployment Environments feature"""
import re
from types import SimpleNamespace
from typing import Any

import asfyaml.asfyaml
import asfyaml.dataobjects
from asfyaml.feature.github.deployment_environments import _create_or_update_deployment_environment
from helpers import YamlTest

# Set .asf.yaml to debug mode
asfyaml.asfyaml.DEBUG = True

valid_github_deployment_environments = YamlTest(
    None,
    None,
    """
github:
    environments:
        test-pypi:
          required_reviewers:
            - id: 1234
          wait_timer: 60
          deployment_branch_policy:
             protected_branches: true
""",
)

invalid_wait_timer = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    re.escape("Deployment Environment validation failed: \n{\n  \"test-pypi\": [\n    \"wait_timer must be between 0 and 43200\"\n  ]\n}"),
    """
github:
    environments:
        test-pypi:
          required_reviewers:
            - id: 1234
          wait_timer: -1
""",
)

invalid_deployment_branch_policy = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    re.escape("Deployment Environment validation failed: \n{\n  \"test-pypi\": [\n    \"protected_branches and policies cannot be enabled at the same time\"\n  ]\n}"),
    """
github:
    environments:
        test-pypi:
          required_reviewers:
            - id: 1234
          wait_timer: 15
          deployment_branch_policy:
            protected_branches: true
            policies:
             - name: main
""",
)

valid_prevent_self_review = YamlTest(
    None,
    None,
    """
github:
    environments:
        test-pypi:
          required_reviewers:
            - id: 1234
          wait_timer: 60
          prevent_self_review: false
""",
)

invalid_prevent_self_review = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "when expecting a boolean",
    """
github:
    environments:
        test-pypi:
          required_reviewers:
            - id: 1234
          prevent_self_review: 123
""",
)

valid_can_admins_bypass = YamlTest(
    None,
    None,
    """
github:
    environments:
        test-pypi:
          required_reviewers:
            - id: 1234
          can_admins_bypass: false
        pypi:
          can_admins_bypass: true
""",
)

invalid_can_admins_bypass = YamlTest(
    asfyaml.asfyaml.ASFYAMLException,
    "when expecting a boolean",
    """
github:
    environments:
        test-pypi:
          can_admins_bypass: sometimes
""",
)


def test_basic_yaml(test_repo: asfyaml.dataobjects.Repository):
    print("[github] Testing deployment environments")

    tests_to_run = (
        valid_github_deployment_environments,
        invalid_wait_timer,
        invalid_deployment_branch_policy,
        valid_prevent_self_review,
        invalid_prevent_self_review,
        valid_can_admins_bypass,
        invalid_can_admins_bypass,
    )

    for test in tests_to_run:
        with test.ctx():
            a = asfyaml.asfyaml.ASFYamlInstance(
                test_repo, "anonymous", config_data=test.yaml, branch=asfyaml.dataobjects.DEFAULT_BRANCH
            )
            a.environments_enabled.add("noop")
            a.no_cache = True
            a.run_parts()


class FakeRequester:
    def __init__(self):
        self.calls: list[dict[str, Any]] = []

    def requestJsonAndCheck(self, method: str, url: str, input: dict[str, Any] | None = None):  # noqa: N802
        self.calls.append({"method": method, "url": url, "input": input})
        return {}, {}


class FakeFeature:
    def __init__(self, requester: FakeRequester, noop_enabled: bool = False):
        self.repository = SimpleNamespace(org_id="apache", name="infrastructure-asfyaml")
        self.ghrepo = SimpleNamespace(_requester=requester)
        self._noop_enabled = noop_enabled

    def noop(self, directive: str) -> bool:
        return self._noop_enabled


ENV_URL = "/repos/apache/infrastructure-asfyaml/environments/"


def run_env(env_name: str, env_config: dict[str, Any], noop_enabled: bool = False) -> FakeRequester:
    requester = FakeRequester()
    _create_or_update_deployment_environment(FakeFeature(requester, noop_enabled), env_name, env_config)
    return requester


def test_can_admins_bypass_defaults_to_true():
    # Always sent, so removing the key from .asf.yaml restores GitHub's default.
    requester = run_env("test-pypi", {})

    assert requester.calls == [
        {
            "method": "PUT",
            "url": ENV_URL + "test-pypi",
            "input": {
                "wait_timer": 0,
                "reviewers": [],
                "prevent_self_review": True,
                "can_admins_bypass": True,
                "deployment_branch_policy": None,
            },
        }
    ]


def test_can_admins_bypass_false():
    requester = run_env(
        "pypi",
        {
            "required_reviewers": [{"id": 1234, "type": "User"}],
            "wait_timer": 5,
            "can_admins_bypass": False,
            "deployment_branch_policy": {"protected_branches": True},
        },
    )

    assert requester.calls == [
        {
            "method": "PUT",
            "url": ENV_URL + "pypi",
            "input": {
                "wait_timer": 5,
                "reviewers": [{"type": "User", "id": 1234}],
                "prevent_self_review": True,
                "can_admins_bypass": False,
                "deployment_branch_policy": {"protected_branches": True, "custom_branch_policies": False},
            },
        }
    ]


def test_can_admins_bypass_true():
    requester = run_env("pypi", {"can_admins_bypass": True})

    assert requester.calls[0]["input"]["can_admins_bypass"] is True


def test_environment_name_is_url_quoted():
    requester = run_env("release/prod", {"can_admins_bypass": False})

    assert requester.calls[0]["url"] == ENV_URL + "release%2Fprod"


def test_noop_makes_no_request():
    requester = run_env("pypi", {"can_admins_bypass": False}, noop_enabled=True)

    assert requester.calls == []
