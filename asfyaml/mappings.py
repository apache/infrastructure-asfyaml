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

import fnmatch
import re

# LDAP to hostname mappings for certain projects.
# We'll get this centralized somewhere...someday.
LDAP_TO_HOSTNAME = {
    "whimsy": "whimsical",
    "empire": "empire-db",
    "webservices": "ws",
    "infrastructure": "infra",
    "comdev": "community",
    "httpcomponents": "hc",
}

# Repository filename syntax for inferring project names.
REPO_RE = re.compile(r"(?:incubator-|terraform-provider-)?([^-.]+)")

# Mailing list overrides. Also to be centralized elsewhere.
ML_OVERRIDES = {
    "www-site": "site-cvs@apache.org",
    "apachecon-planning": "private@apachecon.com",
    "privacy-website": "privacy-commits@apache.org",
}

# Repositories whose website is not the website of their project (PMC), see `Repository.website_hostname`.
# Keys are repository names or fnmatch-style patterns, such as `logging-flume-*`.
WS_HOSTNAME_OVERRIDES = {
    "comdev-events-site": "events.apache.org",
    # Apache Flume is a Logging Services sub-project, with one repository per module
    "logging-flume": "flume.apache.org",
    "logging-flume-*": "flume.apache.org",
    "accumulo-fluo-website": "fluo.apache.org",
    "conferences-cc-website": "communityovercode.apache.org",
    "httpd": "documentation.httpd.apache.org",
}


def ws_hostname_override(repo_name: str) -> str | None:
    """Returns the website hostname of a repository, if it differs from the hostname of its project.

    An exact match of the repository name takes precedence over a pattern match."""
    if repo_name in WS_HOSTNAME_OVERRIDES:
        return WS_HOSTNAME_OVERRIDES[repo_name]
    for pattern, hostname in WS_HOSTNAME_OVERRIDES.items():
        if fnmatch.fnmatchcase(repo_name, pattern):
            return hostname
    return None
