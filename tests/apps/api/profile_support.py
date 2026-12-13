"""The three pieces an analysis profile references, made and validated through the API (the
default caller covers TEAM and signs at submit): the taxonomy `community-feedback` (version
1 validated, 2 a draft), the prompt `classify` (1 validated with {taxonomy}, 2 validated
without it, 3 a draft), the own instructions `entities` (1 validated, 2 a draft)."""

from dataclasses import dataclass, field
from typing import Any

from fastapi.testclient import TestClient

from taxonomy.domain.model.profile_digest import profile_digest
from taxonomy.domain.model.values import Field
from tests.apps.api.conftest import TEAM

TAXONOMY, PROMPT, OWN = "community-feedback", "classify", "entities"
PROMPT_BODY = "Classify the feedback against:\n{taxonomy}\n"
NO_PLACEHOLDER = "Classify the feedback.\n"
OWN_BODY = "malaria: palu; paludisme\nfever: fièvre\n"
REFERENCES: dict[str, Any] = {
    "taxonomy_slug": TAXONOMY,
    "taxonomy_version": 1,
    "prompt_key": PROMPT,
    "prompt_version": 1,
    "own_instructions_key": OWN,
    "own_instructions_version": 1,
}


@dataclass(frozen=True)
class Node:
    code: str
    position: int
    fields: tuple[Field, ...] = ()
    children: tuple["Node", ...] = field(default_factory=tuple)


# The tree made below, as the digest reads it.
TREE = (
    Node("health", 0, (Field("label", "fr", "Santé"),), (Node("fever", 0),)),
    Node("safety", 1),
)
EXPECTED_DIGEST = profile_digest(TREE, PROMPT_BODY, OWN_BODY)


NEW_TAXONOMY = {"slug": TAXONOMY, "name": "Feedback", "content_owner_team_id": TEAM}
HEALTH = {"code": "health", "fields": [{"key": "label", "lang": "fr", "value": "Santé"}]}
NEW_PROMPT = {"key": PROMPT, "name": "Classify", "content_owner_team_id": TEAM, "body": PROMPT_BODY}
NEW_OWN = {"key": OWN, "name": "Entities", "content_owner_team_id": TEAM, "body": OWN_BODY}
COPY_1 = {"copy_from_version": 1}


def steps() -> list[tuple[str, str, Any, str | None]]:
    """(method, path, body, what to remember from the answer) to make the pieces; a path may
    name `{tid}`, the taxonomy's id, and a body `{health}`, the root term's id."""
    t = "/taxonomies/{tid}/versions"
    p = f"/prompts/{PROMPT}"
    o = f"/own-instructions/{OWN}"
    return [
        ("POST", "/taxonomies", NEW_TAXONOMY, "tid"),
        ("POST", f"{t}/1/terms", HEALTH, "health"),
        ("POST", f"{t}/1/terms", {"code": "fever", "parent_id": "{health}"}, None),
        ("POST", f"{t}/1/terms", {"code": "safety"}, None),
        ("POST", f"{t}/1/submit", None, None),
        ("POST", "/taxonomies/{tid}/drafts", COPY_1, None),
        ("POST", "/prompts", NEW_PROMPT, None),
        ("POST", f"{p}/versions/1/submit", None, None),
        ("POST", f"{p}/drafts", COPY_1, None),
        ("PATCH", f"{p}/versions/2", {"body": NO_PLACEHOLDER}, None),
        ("POST", f"{p}/versions/2/submit", None, None),
        ("POST", f"{p}/drafts", COPY_1, None),
        ("POST", "/own-instructions", NEW_OWN, None),
        ("POST", f"{o}/versions/1/submit", None, None),
        ("POST", f"{o}/drafts", COPY_1, None),
    ]


def _filled(value: Any, known: dict[str, str]) -> Any:
    if isinstance(value, str):
        return value.format(**known) if "{" in value and "{taxonomy}" not in value else value
    if isinstance(value, dict):
        return {k: _filled(v, known) for k, v in value.items()}
    return value


def _remember(answer: dict[str, Any], what: str) -> str:
    found = answer["taxonomy"]["id"] if what == "tid" else answer["id"]
    return str(found)


def seed_pieces(api: TestClient) -> None:
    known: dict[str, str] = {}
    for method, path, body, remember in steps():
        response = api.request(method, _filled(path, known), json=_filled(body, known))
        assert response.status_code in (200, 201), (path, response.text)
        if remember is not None:
            known[remember] = _remember(response.json(), remember)


async def seed_pieces_async(api: Any) -> None:
    known: dict[str, str] = {}
    for method, path, body, remember in steps():
        response = await api.request(method, _filled(path, known), json=_filled(body, known))
        assert response.status_code in (200, 201), (path, response.text)
        if remember is not None:
            known[remember] = _remember(response.json(), remember)
