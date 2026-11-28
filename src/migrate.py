"""The migration entrypoint: `alembic upgrade head` against the configured database (the
Cloud SQL instance or TAXONOMY_DATABASE_URL, exactly as the service connects).

    python -m migrate          # the image's migration command (a Cloud Run job)
"""

import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from alembic import command
from alembic.config import Config

ROOT = Path(__file__).resolve().parents[1]
_LOG = logging.getLogger("taxonomy.migrate")


def alembic_config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")
    try:
        command.upgrade(alembic_config(), "head")
    except Exception as error:
        _LOG.error("migration failed: %s: %s", type(error).__name__, error)
        return 1
    _LOG.info("database at head")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
