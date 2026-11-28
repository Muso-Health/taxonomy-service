"""Application errors: a referenced entity does not exist. The edge maps them to 404."""

from uuid import UUID


class ApplicationError(Exception):
    pass


class NotFoundError(ApplicationError):
    pass


class TaxonomyNotFound(NotFoundError):
    def __init__(self, taxonomy_id: UUID) -> None:
        super().__init__(f"no taxonomy {taxonomy_id}")


class VersionNotFound(NotFoundError):
    def __init__(self, taxonomy_id: UUID, version: int) -> None:
        super().__init__(f"taxonomy {taxonomy_id} has no version {version}")


class NotAuthorized(ApplicationError):
    """The caller does not cover the taxonomy's content owner team. The edge maps it to 403."""

    def __init__(self, oid: str) -> None:
        super().__init__(f"{oid} does not cover the content owner team for these countries")


class NoValidation(NotFoundError):
    def __init__(self, version: int) -> None:
        super().__init__(f"version {version} has not been submitted for validation")


class NoActiveVersion(NotFoundError):
    def __init__(self, taxonomy_id: UUID) -> None:
        super().__init__(f"taxonomy {taxonomy_id} has no active version")
