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


class NoActiveVersion(NotFoundError):
    def __init__(self, taxonomy_id: UUID) -> None:
        super().__init__(f"taxonomy {taxonomy_id} has no active version")
