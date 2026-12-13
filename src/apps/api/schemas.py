from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator
from pydantic import Field as Pydantic

from taxonomy.application.authorization import TaxonomyDetail
from taxonomy.application.queries import (
    ResolvedVersion,
    TaxonomyListing,
    TermNode,
    VersionContent,
)
from taxonomy.application.taxonomies import CreatedTaxonomy
from taxonomy.application.validation import ValidationView
from taxonomy.domain.model.taxonomy import Taxonomy
from taxonomy.domain.model.values import Field
from taxonomy.domain.model.version import Term, VersionStatus, VersionSummary


class FieldBody(BaseModel):
    """A label (key "label", lang "fr") or a free attribute ("definition", "inclusion",
    "exclusion", "example"), language optional."""

    key: str
    lang: str | None = None
    value: str

    def to_domain(self) -> Field:
        return Field(key=self.key, lang=self.lang, value=self.value)

    @classmethod
    def of(cls, field: Field) -> Self:
        return cls(key=field.key, lang=field.lang, value=field.value)


class TaxonomyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Pydantic(
        description="The stable handle across environments: a slug, unique, set once here"
    )
    name: str
    description: str = ""
    countries: list[str] = Pydantic(
        default_factory=list, description="ISO 3166-1 alpha-2 codes; empty: every country"
    )
    content_owner_team_id: UUID
    required_signatures: int = Pydantic(
        default=1, ge=1, description="Signatures the content_owner stage needs"
    )


class TaxonomyPatch(BaseModel):
    """Only the members sent change; none can be null. The slug is not here: it is set once,
    at creation (sending it is refused). The team and countries cannot change while a
    version is in validation."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    countries: list[str] | None = None
    content_owner_team_id: UUID | None = None
    required_signatures: int | None = Pydantic(default=None, ge=1)

    @model_validator(mode="after")
    def _none_is_nullable(self) -> Self:
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class TaxonomyOut(BaseModel):
    id: UUID
    slug: str
    name: str
    description: str
    countries: list[str] = Pydantic(description="Sorted; empty: every country")
    content_owner_team_id: UUID
    required_signatures: int
    active_version_id: UUID | None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, taxonomy: Taxonomy) -> Self:
        return cls(
            id=taxonomy.id,
            slug=taxonomy.slug,
            name=taxonomy.name,
            description=taxonomy.description,
            countries=sorted(taxonomy.countries),
            content_owner_team_id=taxonomy.content_owner_team_id,
            required_signatures=taxonomy.required_signatures,
            active_version_id=taxonomy.active_version_id,
            created_at=taxonomy.created_at,
            updated_at=taxonomy.updated_at,
        )


class VersionOut(BaseModel):
    id: UUID
    taxonomy_id: UUID
    version: int
    label: str | None
    status: VersionStatus
    created_at: datetime
    validated_at: datetime | None
    author_oid: str | None = Pydantic(description="Who opened the draft (Entra oid)")
    author_display_name: str | None = Pydantic(
        description="The author's name from their token when opening the draft (name, else "
        "preferred_username); null when unknown"
    )
    deprecated_at: datetime | None = Pydantic(
        description="Set when a validated version was deprecated: it cannot become active"
    )

    @classmethod
    def of(cls, summary: VersionSummary) -> Self:
        return cls(
            id=summary.id,
            taxonomy_id=summary.taxonomy_id,
            version=summary.version,
            label=summary.label,
            status=summary.status,
            created_at=summary.created_at,
            validated_at=summary.validated_at,
            author_oid=summary.author_oid,
            author_display_name=summary.author_display_name,
            deprecated_at=summary.deprecated_at,
        )


class VersionList(BaseModel):
    items: list[VersionOut]


class TaxonomyListItemOut(TaxonomyOut):
    active_version: int | None = Pydantic(description="The active version's number")
    versions: list[VersionOut] = Pydantic(description="Every version, by number, any status")

    @classmethod
    def of_listing(cls, listing: TaxonomyListing) -> Self:
        return cls(
            **TaxonomyOut.of(listing.taxonomy).model_dump(),
            active_version=listing.active_version,
            versions=[VersionOut.of(v) for v in listing.versions],
        )


class TaxonomyDetailOut(TaxonomyOut):
    can_edit: bool = Pydantic(
        description="Whether the caller may open drafts and edit their terms (covers the "
        "content owner team for the taxonomy's countries)"
    )

    @classmethod
    def of_detail(cls, detail: TaxonomyDetail) -> Self:
        return cls(**TaxonomyOut.of(detail.taxonomy).model_dump(), can_edit=detail.can_edit)


class TaxonomyList(BaseModel):
    items: list[TaxonomyListItemOut]


class CreatedTaxonomyOut(BaseModel):
    taxonomy: TaxonomyOut
    draft: VersionOut

    @classmethod
    def of(cls, created: CreatedTaxonomy) -> Self:
        return cls(taxonomy=TaxonomyOut.of(created.taxonomy), draft=VersionOut.of(created.draft))


class OpenDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    copy_from_version: int | None = Pydantic(
        default=None,
        description="The version whose term tree the draft copies; null: the active version",
    )
    label: str | None = None


class ActiveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int | None = Pydantic(
        description="A validated, not deprecated version; null clears the active version"
    )


class TermIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    parent_id: UUID | None = Pydantic(default=None, description="None: a root term")
    position: int | None = Pydantic(default=None, description="None: after the last sibling")
    fields: list[FieldBody] = Pydantic(default_factory=list)


class TermPatch(BaseModel):
    """Only the members sent change. `parent_id: null` moves the term to the root; the
    other members cannot be null. The code is immutable: `code` may only repeat the term's
    own code (422 otherwise)."""

    model_config = ConfigDict(extra="forbid")

    code: str | None = None
    parent_id: UUID | None = None
    position: int | None = None
    fields: list[FieldBody] | None = None

    @model_validator(mode="after")
    def _only_parent_is_nullable(self) -> Self:
        for name in ("code", "position", "fields"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class TermOut(BaseModel):
    id: UUID
    parent_id: UUID | None
    code: str
    position: int
    fields: list[FieldBody]

    @classmethod
    def of(cls, term: Term) -> Self:
        return cls(
            id=term.id,
            parent_id=term.parent_id,
            code=term.code,
            position=term.position,
            fields=[FieldBody.of(f) for f in term.fields],
        )


class TermNodeOut(BaseModel):
    id: UUID
    parent_id: UUID | None
    code: str
    position: int
    fields: list[FieldBody]
    children: list["TermNodeOut"]

    @classmethod
    def of(cls, node: TermNode) -> Self:
        return cls(
            id=node.id,
            parent_id=node.parent_id,
            code=node.code,
            position=node.position,
            fields=[FieldBody.of(f) for f in node.fields],
            children=[TermNodeOut.of(c) for c in node.children],
        )


class VersionContentOut(VersionOut):
    terms: list[TermNodeOut] = Pydantic(description="Root terms in order, each with its subtree")

    @classmethod
    def of_content(cls, content: VersionContent) -> Self:
        summary = VersionOut.of(content.version)
        return cls(**summary.model_dump(), terms=[TermNodeOut.of(n) for n in content.terms])


class SignatureOut(BaseModel):
    signer_oid: str
    signer_display_name: str | None = Pydantic(
        description="The signer's name from their token when signing (name, else "
        "preferred_username); null when unknown"
    )
    signed_at: datetime


class StageOut(BaseModel):
    id: UUID
    role: str
    team_id: UUID = Pydantic(description="Snapshot of the content owner team at submission")
    countries: list[str] = Pydantic(description="Snapshot of the countries; empty: every country")
    required_signatures: int
    opened_at: datetime
    signatures: list[SignatureOut]


class ValidationOut(BaseModel):
    taxonomy_id: UUID
    version: int
    status: VersionStatus
    validated_at: datetime | None
    stage: StageOut

    @classmethod
    def of(cls, view: ValidationView) -> Self:
        stage = view.stage
        return cls(
            taxonomy_id=view.version.taxonomy_id,
            version=view.version.version,
            status=view.version.status,
            validated_at=view.version.validated_at,
            stage=StageOut(
                id=stage.id,
                role=stage.role,
                team_id=stage.team_id,
                countries=sorted(stage.countries),
                required_signatures=stage.required_signatures,
                opened_at=stage.opened_at,
                signatures=[
                    SignatureOut(
                        signer_oid=s.signer_oid,
                        signer_display_name=s.signer_display_name,
                        signed_at=s.signed_at,
                    )
                    for s in stage.signatures
                ],
            ),
        )


class ServiceTermOut(BaseModel):
    """A term for backend consumers: no ids, its fields as stored, its children nested."""

    code: str
    position: int
    fields: list[FieldBody]
    children: list["ServiceTermOut"]

    @classmethod
    def of(cls, node: TermNode) -> Self:
        return cls(
            code=node.code,
            position=node.position,
            fields=[FieldBody.of(f) for f in node.fields],
            children=[ServiceTermOut.of(c) for c in node.children],
        )


class ServiceVersionOut(BaseModel):
    taxonomy_id: UUID
    slug: str
    name: str
    countries: list[str] = Pydantic(description="Sorted; empty: every country")
    version: int
    status: VersionStatus
    terms: list[ServiceTermOut] = Pydantic(description="Root terms in order, children nested")

    @classmethod
    def of(cls, resolved: ResolvedVersion) -> Self:
        taxonomy, content = resolved.taxonomy, resolved.content
        return cls(
            taxonomy_id=taxonomy.id,
            slug=taxonomy.slug,
            name=taxonomy.name,
            countries=sorted(taxonomy.countries),
            version=content.version.version,
            status=content.version.status,
            terms=[ServiceTermOut.of(n) for n in content.terms],
        )
