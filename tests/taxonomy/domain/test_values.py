import pytest

from taxonomy.domain.errors import InvalidValue
from taxonomy.domain.model.values import Field, country_codes, slug


def test_a_field_normalises_key_and_language() -> None:
    field = Field(key=" label ", lang="FR", value="Paludisme")
    assert (field.key, field.lang, field.value) == ("label", "fr", "Paludisme")


def test_a_field_language_is_optional() -> None:
    assert Field(key="definition", lang=None, value="x").lang is None


@pytest.mark.parametrize(
    ("key", "lang", "value"),
    [("", None, "x"), ("  ", None, "x"), ("label", "", "x"), ("label", "fr", "  ")],
)
def test_a_field_rejects_blank_parts(key: str, lang: str | None, value: str) -> None:
    with pytest.raises(InvalidValue):
        Field(key=key, lang=lang, value=value)


def test_country_codes_are_upper_case_alpha_2() -> None:
    assert country_codes(["ml", "CI", "ml"]) == frozenset({"ML", "CI"})
    for bad in (["MLI"], ["1A"], [""]):
        with pytest.raises(InvalidValue):
            country_codes(bad)


def test_a_slug_is_kebab_case_or_absent() -> None:
    assert slug("icd-10") == "icd-10"
    assert slug(None) is None
    for bad in ("", "ICD", "icd 10", "-icd", "icd--10"):
        with pytest.raises(InvalidValue):
            slug(bad)
