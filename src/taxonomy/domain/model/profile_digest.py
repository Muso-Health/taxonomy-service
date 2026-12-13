"""The cross-environment identity of an analysis profile: the sha256 of a canonical JSON of
the RESOLVED content of its three pieces, never of their ids or version numbers.

Canonical form: {"taxonomy": [term...], "prompt": body, "own_instructions": body}, where a
term is {"code", "fields": [{"key", "lang", "value"}...] in stored order, "children": [term...]
in (position, code) order}. The taxonomy's name, slug and countries, term ids and the raw
position numbers are left out: two trees in the same order are the same content. Bodies are
taken verbatim. Serialised with sorted object keys, no whitespace and UTF-8 kept as is; only
the lists (fields, children, the roots) carry an order."""

import hashlib
import json
from collections.abc import Sequence
from typing import Protocol


class DigestField(Protocol):
    @property
    def key(self) -> str: ...
    @property
    def lang(self) -> str | None: ...
    @property
    def value(self) -> str: ...


class DigestTerm(Protocol):
    @property
    def code(self) -> str: ...
    @property
    def position(self) -> int: ...
    @property
    def fields(self) -> Sequence[DigestField]: ...
    @property
    def children(self) -> Sequence["DigestTerm"]: ...


def _terms(terms: Sequence[DigestTerm]) -> list[dict[str, object]]:
    return [
        {
            "code": t.code,
            "fields": [{"key": f.key, "lang": f.lang, "value": f.value} for f in t.fields],
            "children": _terms(t.children),
        }
        for t in sorted(terms, key=lambda t: (t.position, t.code))
    ]


def canonical_content(
    terms: Sequence[DigestTerm], prompt_body: str, own_instructions_body: str
) -> str:
    content = {
        "taxonomy": _terms(terms),
        "prompt": prompt_body,
        "own_instructions": own_instructions_body,
    }
    return json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def profile_digest(
    terms: Sequence[DigestTerm], prompt_body: str, own_instructions_body: str
) -> str:
    """The sha256 hex of the canonical content's UTF-8 bytes."""
    canonical = canonical_content(terms, prompt_body, own_instructions_body)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
