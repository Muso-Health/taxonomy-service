import hashlib
import json
from dataclasses import dataclass, field, replace

from taxonomy.domain.model.profile_digest import canonical_content, profile_digest
from taxonomy.domain.model.values import Field

PROMPT = "Classify against:\n{taxonomy}\n"
OWN = "malaria: palu; paludisme\ncough: toux\n"


@dataclass(frozen=True)
class Node:
    code: str
    position: int
    fields: tuple[Field, ...] = ()
    children: tuple["Node", ...] = field(default_factory=tuple)


def tree(*, offset: int = 0, step: int = 1) -> tuple[Node, ...]:
    return (
        Node(
            "resp",
            0 + offset,
            (Field("label", "fr", "Respiratoire"), Field("label", "en", "Respiratory")),
            (
                Node("cough", offset, (Field("label", "fr", "Toux"),)),
                Node("fever", offset + step, (Field("definition", None, "Hot"),)),
            ),
        ),
        Node("dig", offset + step, (Field("label", "fr", "Digestif"),)),
    )


def digest(terms: tuple[Node, ...] = tree(), prompt: str = PROMPT, own: str = OWN) -> str:
    return profile_digest(terms, prompt, own)


def test_the_digest_is_the_sha256_of_the_canonical_json() -> None:
    terms = (Node("a", 3, (Field("label", "fr", "É"),), (Node("b", 0),)),)
    expected = {
        "taxonomy": [
            {
                "code": "a",
                "fields": [{"key": "label", "lang": "fr", "value": "É"}],
                "children": [{"code": "b", "fields": [], "children": []}],
            }
        ],
        "prompt": PROMPT,
        "own_instructions": OWN,
    }
    text = json.dumps(expected, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert canonical_content(terms, PROMPT, OWN) == text
    assert digest(terms) == hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_the_digest_is_deterministic_and_hex() -> None:
    assert digest() == digest()
    assert len(digest()) == 64
    assert int(digest(), 16) >= 0


def test_raw_positions_do_not_count_only_their_order() -> None:
    assert digest(tree(offset=0, step=1)) == digest(tree(offset=7, step=40))


def test_children_follow_position_then_code_whatever_the_given_order() -> None:
    a, b = Node("a", 1), Node("b", 1)
    first = Node("z", 0)
    assert digest((b, a, first)) == digest((first, a, b))
    assert digest((Node("x", 0), Node("y", 1))) != digest((Node("x", 1), Node("y", 0)))


def test_child_order_counts() -> None:
    swapped = (Node("p", 0, (), (Node("b", 0), Node("a", 1))),)
    ordered = (Node("p", 0, (), (Node("a", 0), Node("b", 1))),)
    assert digest(swapped) != digest(ordered)


def test_any_change_of_a_code_or_field_changes_the_digest() -> None:
    base = tree()
    root = base[0]
    variants = [
        (replace(root, code="resp2"), base[1]),
        (replace(root, fields=(Field("label2", "fr", "Respiratoire"), root.fields[1])), base[1]),
        (replace(root, fields=(Field("label", "de", "Respiratoire"), root.fields[1])), base[1]),
        (replace(root, fields=(Field("label", None, "Respiratoire"), root.fields[1])), base[1]),
        (replace(root, fields=(Field("label", "fr", "Respiratoires"), root.fields[1])), base[1]),
        (replace(root, children=root.children[:1]), base[1]),
    ]
    for variant in variants:
        assert digest(variant) != digest(base)


def test_field_order_counts() -> None:
    root = tree()[0]
    reversed_fields = (replace(root, fields=tuple(reversed(root.fields))), tree()[1])
    assert digest(reversed_fields) != digest()


def test_any_byte_of_a_body_counts() -> None:
    assert digest(prompt=PROMPT + " ") != digest()
    assert digest(prompt=PROMPT.replace("\n", "\r\n")) != digest()
    assert digest(own=OWN.rstrip("\n")) != digest()


def test_the_pieces_are_not_interchangeable() -> None:
    assert digest(prompt=OWN, own=PROMPT) != digest()
