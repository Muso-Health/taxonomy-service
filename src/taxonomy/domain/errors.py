"""Domain errors. The edge maps each family to a status: Invalid -> 422, Conflict -> 409,
NotFound -> 404."""


class DomainError(Exception):
    pass


class Invalid(DomainError):
    """The request is malformed for the model."""


class Conflict(DomainError):
    """The request is well formed but clashes with the current state."""


class NotFound(DomainError):
    pass


class InvalidValue(Invalid):
    pass


class InvalidParent(Invalid):
    pass


class VersionNotEditable(Conflict):
    def __init__(self, version: int, status: str) -> None:
        super().__init__(f"version {version} is {status}: only a draft can be edited")


class VersionAlreadyOpen(Conflict):
    """Names the open version when known, so a caller can open it instead."""

    def __init__(self, version: int | None = None, status: str | None = None) -> None:
        self.version = version
        self.status = status
        which = f"version {version}" if version is not None else "a version"
        state = status if status is not None else "draft or in validation"
        super().__init__(f"{which} is already open ({state}): only one version is open at a time")


class DuplicateVersion(Conflict):
    def __init__(self, version: int) -> None:
        super().__init__(f"version {version} already exists")


class DuplicateTermCode(Conflict):
    def __init__(self, code: str | None = None) -> None:
        which = f"code {code!r}" if code is not None else "that code"
        super().__init__(f"a term with {which} already exists under the same parent")


class TermCodeImmutable(Invalid):
    def __init__(self, code: str) -> None:
        super().__init__(
            f"a term's code is immutable: {code!r} is set when the term is created and an "
            "edit cannot change it"
        )


class SlugAlreadyUsed(Conflict):
    def __init__(self, slug: str | None) -> None:
        super().__init__(f"the slug {slug!r} is already used by another taxonomy")


class TermNotFound(NotFound):
    def __init__(self, term_id: object) -> None:
        super().__init__(f"no term {term_id} in this version")


class ValidationInProgress(Conflict):
    def __init__(self) -> None:
        super().__init__(
            "a version is in validation: the content owner team and the countries cannot change"
        )


class Forbidden(DomainError):
    """The caller may not do this."""


class VersionNotSubmittable(Conflict):
    def __init__(self, version: int, status: str) -> None:
        super().__init__(f"version {version} is {status}: only a draft can be submitted")


class VersionNotInValidation(Conflict):
    def __init__(self, version: int, status: str) -> None:
        super().__init__(f"version {version} is {status}: only a version in validation is signed")


class AlreadySigned(Conflict):
    def __init__(self, signer_oid: str) -> None:
        super().__init__(f"{signer_oid} has already signed this validation")


class SignerNotCovering(Forbidden):
    def __init__(self, signer_oid: str) -> None:
        super().__init__(
            f"{signer_oid} does not cover the stage's team for its countries: cannot sign"
        )


class VersionNotActivatable(Conflict):
    def __init__(self, version: int, why: str) -> None:
        super().__init__(f"version {version} is {why}: only a validated version can be active")


class VersionNotDeprecatable(Conflict):
    def __init__(self, version: int, status: str) -> None:
        super().__init__(f"version {version} is {status}: only a validated version is deprecated")


class ActiveVersionDeprecation(Conflict):
    def __init__(self, version: int) -> None:
        super().__init__(
            f"version {version} is active: activate another version or clear the active "
            "version before deprecating it"
        )


class TeamNotInCatalog(Conflict):
    """The taxonomy names a content owner team the data catalog does not know."""

    def __init__(self, team_id: object) -> None:
        super().__init__(f"team {team_id} not found in the data catalog")


class InvalidPromptBody(InvalidValue):
    pass


class PromptKeyAlreadyUsed(Conflict):
    def __init__(self, key: str) -> None:
        super().__init__(f"the key {key!r} is already used by another prompt")


class PromptSignerNotCovering(SignerNotCovering):
    def __init__(self, signer_oid: str) -> None:
        Forbidden.__init__(self, f"{signer_oid} does not cover the stage's team: cannot sign")


class InvalidOwnInstructionsBody(InvalidValue):
    pass


class OwnInstructionsKeyAlreadyUsed(Conflict):
    def __init__(self, key: str) -> None:
        super().__init__(f"the key {key!r} is already used by other own instructions")


class OwnInstructionsSignerNotCovering(SignerNotCovering):
    def __init__(self, signer_oid: str) -> None:
        Forbidden.__init__(self, f"{signer_oid} does not cover the stage's team: cannot sign")


class InvalidProfileReferences(InvalidValue):
    pass


class AnalysisProfileKeyAlreadyUsed(Conflict):
    def __init__(self, key: str) -> None:
        super().__init__(f"the key {key!r} is already used by another analysis profile")


class AnalysisProfileSignerNotCovering(SignerNotCovering):
    def __init__(self, signer_oid: str) -> None:
        Forbidden.__init__(self, f"{signer_oid} does not cover the stage's team: cannot sign")
