"""The ONE SQLAlchemy MetaData. Every table module is imported here so Alembic sees it."""

from sqlalchemy import MetaData

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=NAMING)

from taxonomy.infrastructure.persistence.schema import (  # noqa: E402
    analysis_profile_tables,
    own_instructions_tables,
    prompt_tables,
    tables,
)

__all__ = [
    "analysis_profile_tables",
    "metadata",
    "own_instructions_tables",
    "prompt_tables",
    "tables",
]
