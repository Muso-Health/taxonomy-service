"""Application errors: a referenced entity does not exist. The edge maps them to 404."""

from uuid import UUID


class ApplicationError(Exception):
    pass


class NotFoundError(ApplicationError):
    pass


class TaxonomyNotFound(NotFoundError):
    def __init__(self, taxonomy_id: UUID) -> None:
        super().__init__(f"no taxonomy {taxonomy_id}")


class TaxonomySlugNotFound(NotFoundError):
    def __init__(self, slug: str) -> None:
        super().__init__(f"no taxonomy with the slug {slug!r}")


class VersionNotFound(NotFoundError):
    def __init__(self, taxonomy_id: UUID, version: int) -> None:
        super().__init__(f"taxonomy {taxonomy_id} has no version {version}")


class NotAuthorized(ApplicationError):
    """The caller does not cover the taxonomy's content owner team. The edge maps it to 403."""

    def __init__(self, oid: str) -> None:
        super().__init__(f"{oid} does not cover the content owner team for these countries")


class MembershipError(ApplicationError):
    """The membership port could not answer. Never read as "does not cover"."""


class MembershipConfigurationError(MembershipError):
    """The catalog refused the service key, the key lacks the capability, or the answer
    broke the contract: an operator must act. The edge answers 502."""


class MembershipUnavailable(MembershipError):
    """A transient failure (timeout, network, 5xx): retrying may succeed. The edge answers
    503."""


class ConcurrentChange(ApplicationError):
    """What membership was checked against changed before the write: retry. The edge
    answers 409."""

    def __init__(self) -> None:
        super().__init__(
            "the taxonomy's content owner team or countries changed while membership was "
            "checked: retry"
        )


class NoValidation(NotFoundError):
    def __init__(self, version: int) -> None:
        super().__init__(f"version {version} has not been submitted for validation")


class NoActiveVersion(NotFoundError):
    def __init__(self, taxonomy_id: UUID) -> None:
        super().__init__(f"taxonomy {taxonomy_id} has no active version")


class NoActiveVersionToCopy(NotFoundError):
    def __init__(self, taxonomy_id: UUID) -> None:
        super().__init__(
            f"taxonomy {taxonomy_id} has no active version to copy: name copy_from_version"
        )


class PromptNotFound(NotFoundError):
    def __init__(self, key: str) -> None:
        super().__init__(f"no prompt {key!r}")


class PromptVersionNotFound(NotFoundError):
    def __init__(self, key: str, version: int) -> None:
        super().__init__(f"prompt {key!r} has no version {version}")


class NoActivePromptVersionToCopy(NotFoundError):
    def __init__(self, key: str) -> None:
        super().__init__(f"prompt {key!r} has no active version to copy: name copy_from_version")


class PromptNotAuthorized(NotAuthorized):
    def __init__(self, oid: str) -> None:
        ApplicationError.__init__(self, f"{oid} does not cover the prompt's content owner team")


class PromptConcurrentChange(ConcurrentChange):
    def __init__(self) -> None:
        ApplicationError.__init__(
            self,
            "the prompt's content owner team changed while membership was checked: retry",
        )


class NoActivePromptVersion(NotFoundError):
    def __init__(self, key: str) -> None:
        super().__init__(f"prompt {key!r} has no active version")


class OwnInstructionsNotFound(NotFoundError):
    def __init__(self, key: str) -> None:
        super().__init__(f"no own instructions {key!r}")


class OwnInstructionsVersionNotFound(NotFoundError):
    def __init__(self, key: str, version: int) -> None:
        super().__init__(f"own instructions {key!r} have no version {version}")


class NoActiveOwnInstructionsVersionToCopy(NotFoundError):
    def __init__(self, key: str) -> None:
        super().__init__(
            f"own instructions {key!r} have no active version to copy: name copy_from_version"
        )


class OwnInstructionsNotAuthorized(NotAuthorized):
    def __init__(self, oid: str) -> None:
        ApplicationError.__init__(
            self, f"{oid} does not cover the own instructions' content owner team"
        )


class OwnInstructionsConcurrentChange(ConcurrentChange):
    def __init__(self) -> None:
        ApplicationError.__init__(
            self,
            "the own instructions' content owner team changed while membership was checked: retry",
        )


class NoActiveOwnInstructionsVersion(NotFoundError):
    def __init__(self, key: str) -> None:
        super().__init__(f"own instructions {key!r} have no active version")
