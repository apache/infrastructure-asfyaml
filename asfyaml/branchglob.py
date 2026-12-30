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

"""Anchored shell-style globs for matching branch names.

The syntax follows the fnmatch style GitHub uses for branch protection rules and ruleset
``includes``/``excludes`` (and that ``protected_tags`` used): Ruby's ``File.fnmatch`` with
``File::FNM_PATHNAME``. A pattern means the same thing here as it does in a ruleset:

- ``*`` matches any run of characters except ``/``
- ``**/``, as a whole path segment, matches zero or more leading segments, so ``release/**/*``
  matches ``release/v1`` and ``release/v1/rc1``. Anywhere else ``**`` is the same as ``*``.
- ``?`` matches one character except ``/``
- ``[abc]``, ``[a-z]`` match one character from the set; ``[!abc]`` or ``[^abc]`` negate it.
  A set never matches ``/``.
- ``\\x`` matches ``x`` literally
- everything else matches itself

A pattern always has to match the whole branch name: ``main`` does not match ``maintenance``.

Matching does not use regular expressions. It simulates the pattern as a small automaton,
so its cost is bounded by ``len(pattern) * len(branch)`` whatever the pattern looks like,
and no pattern can backtrack catastrophically.
"""

from dataclasses import dataclass

# Token kinds
_LITERAL = "literal"
_ANY_CHAR = "any_char"  # ?
_STAR = "star"  # *
_GLOBSTAR = "globstar"  # **/ as a whole segment
_CHAR_SET = "char_set"  # [...]


class GlobError(ValueError):
    """Raised when a glob pattern is malformed."""


@dataclass(frozen=True)
class _CharSet:
    negated: bool
    chars: frozenset[str]
    ranges: tuple[tuple[str, str], ...]

    def matches(self, ch: str) -> bool:
        if ch == "/":
            return False
        found = ch in self.chars or any(lo <= ch <= hi for lo, hi in self.ranges)
        return found != self.negated


_Token = tuple[str, object]


def _parse_char_set(pattern: str, start: int) -> tuple[_CharSet, int]:
    """Parse a ``[...]`` set whose ``[`` is at ``start``. Returns the set and the index after ``]``."""
    i = start + 1
    negated = False
    if i < len(pattern) and pattern[i] in "!^":
        negated = True
        i += 1
    members: list[str] = []
    # A "]" right after the opening bracket (or its negation) is a member, not the end.
    first = True
    while i < len(pattern):
        ch = pattern[i]
        if ch == "]" and not first:
            break
        if ch == "\\":
            if i + 1 >= len(pattern):
                raise GlobError(f"dangling escape at position {i}")
            i += 1
            ch = pattern[i]
        members.append(ch)
        first = False
        i += 1
    else:
        raise GlobError(f"unterminated character set starting at position {start}")

    chars: set[str] = set()
    ranges: list[tuple[str, str]] = []
    j = 0
    while j < len(members):
        if j + 2 < len(members) and members[j + 1] == "-":
            lo, hi = members[j], members[j + 2]
            if lo > hi:
                raise GlobError(f"invalid range {lo}-{hi} in character set starting at position {start}")
            ranges.append((lo, hi))
            j += 3
        else:
            chars.add(members[j])
            j += 1
    return _CharSet(negated, frozenset(chars), tuple(ranges)), i + 1


def _tokenize(pattern: str) -> list[_Token]:
    tokens: list[_Token] = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            j = i
            while j < len(pattern) and pattern[j] == "*":
                j += 1
            segment_start = i == 0 or pattern[i - 1] == "/"
            if j - i >= 2 and segment_start and j < len(pattern) and pattern[j] == "/":
                tokens.append((_GLOBSTAR, None))
                j += 1  # the "/" belongs to the globstar
            else:
                tokens.append((_STAR, None))
            i = j
        elif ch == "?":
            tokens.append((_ANY_CHAR, None))
            i += 1
        elif ch == "[":
            char_set, i = _parse_char_set(pattern, i)
            tokens.append((_CHAR_SET, char_set))
        elif ch == "\\":
            if i + 1 >= len(pattern):
                raise GlobError(f"dangling escape at position {i}")
            tokens.append((_LITERAL, pattern[i + 1]))
            i += 2
        else:
            tokens.append((_LITERAL, ch))
            i += 1
    return tokens


class BranchGlob:
    """A compiled, anchored branch-name glob. Raises GlobError if the pattern is malformed."""

    def __init__(self, pattern: str):
        self.pattern = pattern
        self._tokens = _tokenize(pattern)

    def __repr__(self) -> str:
        return f"BranchGlob({self.pattern!r})"

    def _closure(self, states: set[int]) -> set[int]:
        """Add the states reachable without consuming input (a star may match nothing)."""
        stack = list(states)
        while stack:
            i = stack.pop()
            if i < len(self._tokens) and self._tokens[i][0] in (_STAR, _GLOBSTAR) and i + 1 not in states:
                states.add(i + 1)
                stack.append(i + 1)
        return states

    def fullmatch(self, name: str) -> bool:
        """Return True if the whole of ``name`` matches the pattern."""
        end = len(self._tokens)
        states = self._closure({0})
        for ch in name:
            following: set[int] = set()
            for i in states:
                if i == end:
                    continue
                kind, value = self._tokens[i]
                if kind == _STAR:
                    if ch != "/":
                        following.add(i)
                elif kind == _GLOBSTAR:
                    # Consume anything; leave only right after a "/", so what it matched ends in "/".
                    following.add(i)
                    if ch == "/":
                        following.add(i + 1)
                elif kind == _ANY_CHAR:
                    if ch != "/":
                        following.add(i + 1)
                elif kind == _CHAR_SET:
                    assert isinstance(value, _CharSet)
                    if value.matches(ch):
                        following.add(i + 1)
                elif value == ch:
                    following.add(i + 1)
            if not following:
                return False
            states = self._closure(following)
        return end in states
