import logging
from collections.abc import Set
from uuid import UUID

logger = logging.getLogger(__name__)


class NoMembership:
    """Until the data catalog adapter exists: nobody covers any team (fail closed), so every
    governance action is refused with 403."""

    async def covers(self, oid: str, team_id: UUID, countries: Set[str]) -> bool:
        logger.info("Membership not configured: %s does not cover team %s", oid, team_id)
        return False
