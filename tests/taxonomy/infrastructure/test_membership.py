from uuid import uuid4

from taxonomy.infrastructure.memory.membership import InMemoryMembership


async def test_nobody_covers_anything_by_default() -> None:
    assert not await InMemoryMembership().covers("alice", uuid4(), frozenset({"ML"}))


async def test_a_grant_for_every_country_covers_any_countries() -> None:
    team = uuid4()
    membership = InMemoryMembership()
    membership.grant("alice", team)
    assert await membership.covers("alice", team, frozenset({"ML"}))
    assert await membership.covers("alice", team, frozenset())
    assert not await membership.covers("alice", uuid4(), frozenset({"ML"}))
    assert not await membership.covers("bob", team, frozenset({"ML"}))


async def test_a_country_grant_covers_overlapping_countries_only() -> None:
    team = uuid4()
    membership = InMemoryMembership()
    membership.grant("alice", team, countries={"ML"})
    assert await membership.covers("alice", team, frozenset({"ML", "CI"}))
    assert not await membership.covers("alice", team, frozenset({"CI"}))
    # A taxonomy for every country needs a grant for every country.
    assert not await membership.covers("alice", team, frozenset())


async def test_a_grant_can_be_revoked() -> None:
    team = uuid4()
    membership = InMemoryMembership()
    membership.grant("alice", team)
    membership.revoke("alice", team)
    assert not await membership.covers("alice", team, frozenset())
