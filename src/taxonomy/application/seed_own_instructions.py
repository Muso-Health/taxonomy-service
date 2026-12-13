"""Importing own instructions (an entity dictionary validated elsewhere, migrated in): created
by key when absent, as version 1 that goes through the normal validation, unlike a seeded
taxonomy. The author must cover the content owner team (asked of membership with no
transaction open, like every write); then, in ONE write, the resource and its draft are
created, the draft is submitted (the covering author signs it at once, which validates it:
one signature is required) and made active. Idempotent on the key: when present, nothing
changes. A failure leaves nothing behind."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from taxonomy.application.own_instructions_authorization import ensure_own_instructions_owner
from taxonomy.application.ports.clock import Clock
from taxonomy.application.ports.membership import Membership
from taxonomy.application.ports.persistence import Persistence
from taxonomy.domain.errors import InvalidValue
from taxonomy.domain.model.own_instructions import OwnInstructions
from taxonomy.domain.model.own_instructions_version import OwnInstructionsVersion


@dataclass(frozen=True, slots=True)
class ImportOwnInstructions:
    """`body`: the dictionary exactly as read. `author_oid`: who the version is authored and
    signed by (an Entra oid covering the team); `label`: the version's label (its source)."""

    key: str
    name: str
    description: str
    content_owner_team_id: UUID
    body: str
    author_oid: str
    author_display_name: str | None = None
    label: str | None = None


@dataclass(frozen=True, slots=True)
class ImportOutcome:
    """`created`: false when own instructions with the key were already there (untouched);
    `active_version`: the active version's number (None when present without one)."""

    created: bool
    key: str
    own_instructions_id: UUID
    active_version: int | None


class ImportOwnInstructionsHandler:
    def __init__(self, persistence: Persistence, membership: Membership, clock: Clock) -> None:
        self._persistence = persistence
        self._membership = membership
        self._clock = clock

    async def __call__(self, command: ImportOwnInstructions) -> ImportOutcome:
        async with self._persistence.reading() as repos:
            existing = await repos.own_instructions.get(command.key)
            versions = (
                await repos.own_instructions_versions.summaries(existing.id)
                if existing is not None
                else []
            )
        if existing is not None:
            active = next((v.version for v in versions if v.id == existing.active_version_id), None)
            return ImportOutcome(False, existing.key, existing.id, active)
        now = self._clock.now()
        aggregate = OwnInstructions.create(
            id=uuid4(),
            key=command.key,
            name=command.name,
            description=command.description,
            content_owner_team_id=command.content_owner_team_id,
            now=now,
        )
        draft = OwnInstructionsVersion.first_draft(
            id=uuid4(),
            own_instructions_id=aggregate.id,
            now=now,
            body=command.body,
            label=command.label,
            author_oid=command.author_oid,
            author_display_name=command.author_display_name,
        )
        # The author covers the team: allowed to create, and signs at submit.
        await ensure_own_instructions_owner(
            self._membership, command.author_oid, aggregate.content_owner_team_id
        )
        async with self._persistence.writing() as repos:
            await repos.own_instructions.add(aggregate)
            draft.submit(stage_id=uuid4(), own_instructions=aggregate, now=now, author_covers=True)
            if not draft.is_validated:
                raise InvalidValue("the imported version did not validate at submit")
            await repos.own_instructions_versions.add(draft)
            aggregate.set_active(draft, now=now)
            await repos.own_instructions.save(aggregate)
        return ImportOutcome(True, aggregate.key, aggregate.id, draft.version)
