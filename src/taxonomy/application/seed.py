"""Seeding: a taxonomy entered as an already validated, active version 1 (operational
content validated outside the service), idempotent on its slug.

The tree has two levels: one root term per group, then one term per category under its
group, both in the order given. Every code is kept as given (a group and one of its
categories may share one: codes are unique among siblings only)."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from taxonomy.application.ports.clock import Clock
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import TaxonomyVersion, Term
from taxonomy.domain.repositories import TaxonomyRepository, TaxonomyVersionRepository

# Term fields: the French label, the attributes in English, provenance tags without language.
LABEL, DESCRIPTION, PROVENANCE_TAG = "label", "description", "provenance_tag"
CATEGORY_ATTRIBUTES = ("definition", "inclusion", "exclusion", "example")


@dataclass(frozen=True, slots=True)
class SeedCategory:
    code: str
    label_fr: str
    provenance_tags: tuple[str, ...]
    definition: str
    inclusion: str
    exclusion: str
    example: str


@dataclass(frozen=True, slots=True)
class SeedGroup:
    code: str
    label_fr: str
    description: str
    categories: tuple[SeedCategory, ...]


@dataclass(frozen=True, slots=True)
class SeedTaxonomy:
    slug: str
    name: str
    description: str
    countries: frozenset[str]
    content_owner_team_id: UUID
    required_signatures: int
    groups: tuple[SeedGroup, ...]
    # Where the content comes from; kept as the version's label.
    source: str | None = None

    @property
    def category_count(self) -> int:
        return sum(len(g.categories) for g in self.groups)


@dataclass(frozen=True, slots=True)
class SeedOutcome:
    """`created`: false when a taxonomy with the slug was already there (then untouched)."""

    created: bool
    taxonomy_id: UUID
    slug: str
    version: int
    groups: int
    categories: int


def group_fields(group: SeedGroup) -> tuple[Field, ...]:
    return (
        Field(key=LABEL, lang="fr", value=group.label_fr),
        Field(key=DESCRIPTION, lang="en", value=group.description),
    )


def category_fields(category: SeedCategory) -> tuple[Field, ...]:
    attributes = tuple(
        Field(key=key, lang="en", value=getattr(category, key)) for key in CATEGORY_ATTRIBUTES
    )
    tags = tuple(Field(key=PROVENANCE_TAG, lang=None, value=t) for t in category.provenance_tags)
    return (Field(key=LABEL, lang="fr", value=category.label_fr), *attributes, *tags)


def seed_terms(groups: tuple[SeedGroup, ...]) -> list[Term]:
    terms: list[Term] = []
    for position, group in enumerate(groups):
        root = Term(
            id=uuid4(),
            parent_id=None,
            code=group.code,
            position=position,
            fields=group_fields(group),
        )
        terms.append(root)
        terms.extend(
            Term(
                id=uuid4(),
                parent_id=root.id,
                code=category.code,
                position=index,
                fields=category_fields(category),
            )
            for index, category in enumerate(group.categories)
        )
    return terms


class SeedTaxonomyHandler:
    """In one write: nothing when the slug is taken; else the taxonomy, its seeded version 1
    and the active pointer on it. A concurrent seed of the same slug fails on the slug
    (SlugAlreadyUsed) and leaves nothing behind."""

    def __init__(
        self, taxonomies: TaxonomyRepository, versions: TaxonomyVersionRepository, clock: Clock
    ) -> None:
        self._taxonomies = taxonomies
        self._versions = versions
        self._clock = clock

    async def __call__(self, command: SeedTaxonomy) -> SeedOutcome:
        existing = await self._taxonomies.list(slug=command.slug)
        if existing:
            return self._outcome(command, existing[0].id, created=False)
        now = self._clock.now()
        taxonomy = Taxonomy.create(
            id=uuid4(),
            slug=command.slug,
            name=command.name,
            description=command.description,
            countries=command.countries,
            content_owner_team_id=command.content_owner_team_id,
            required_signatures=command.required_signatures,
            now=now,
        )
        version = TaxonomyVersion.seeded(
            id=uuid4(),
            taxonomy_id=taxonomy.id,
            now=now,
            terms=seed_terms(command.groups),
            label=command.source,
        )
        await self._taxonomies.add(taxonomy)
        await self._versions.add(version)
        taxonomy.set_active(version, now=now)
        await self._taxonomies.save(taxonomy)
        return self._outcome(command, taxonomy.id, created=True)

    @staticmethod
    def _outcome(command: SeedTaxonomy, taxonomy_id: UUID, *, created: bool) -> SeedOutcome:
        return SeedOutcome(
            created=created,
            taxonomy_id=taxonomy_id,
            slug=command.slug,
            version=1,
            groups=len(command.groups),
            categories=command.category_count,
        )
