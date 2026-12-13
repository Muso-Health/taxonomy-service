import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum

from taxonomy.domain.errors import InvalidValue

_COUNTRY = re.compile(r"^[A-Z]{2}$")
_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_SLUG = 100


class Unset(Enum):
    """An argument left out of a partial change (distinct from None, which may be a value)."""

    UNSET = "UNSET"


UNSET = Unset.UNSET


def required_text(value: str, what: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise InvalidValue(f"{what} is required")
    return stripped


@dataclass(frozen=True, slots=True)
class Field:
    """One value on a term: a label in a language (key "label", lang "fr"), or a free
    attribute ("definition", "inclusion", "exclusion", "example"), language optional.
    Key and language are trimmed, the language lower-cased (language tags ignore case)."""

    key: str
    lang: str | None
    value: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "key", required_text(self.key, "a field key"))
        if self.lang is not None:
            object.__setattr__(self, "lang", required_text(self.lang, "a field lang").lower())
        if not self.value.strip():
            raise InvalidValue(f"the field {self.key!r} needs a value")


def country_code(value: str) -> str:
    code = value.strip().upper()
    if not _COUNTRY.match(code):
        raise InvalidValue(f"{value!r} is not an ISO 3166-1 alpha-2 country code")
    return code


def country_codes(values: Iterable[str]) -> frozenset[str]:
    """A taxonomy's countries. Empty means every country."""
    return frozenset(country_code(v) for v in values)


def required_slug(value: str | None) -> str:
    """A slug that must be there: a taxonomy's stable, cross-environment handle."""
    if value is None:
        raise InvalidValue("a slug is required")
    checked = slug(value)
    assert checked is not None
    return checked


def slug(value: str | None) -> str | None:
    if value is None:
        return None
    if len(value) > MAX_SLUG or not _SLUG.match(value):
        raise InvalidValue(f"{value!r} is not a slug (lower-case words joined by single hyphens)")
    return value
