"""Team membership from the data catalog: its service coverage endpoint.

    GET {catalog}/service/teams/{team_id}/coverage?oid=...&country=ML&country=CI
    X-API-Key: <the taxonomy service's service-account key>
    200 {"covers": bool, "registered": bool}

Only a 200 with a boolean `covers` is an answer. 404: the team is unknown to the catalog;
401/403: the key is refused or lacks the capability; any other answer breaks the contract;
5xx, 429, timeouts and network failures are transient. Nothing is cached: authorization is
asked fresh every time. The key never appears in errors or logs.
"""

import logging
from collections.abc import Set
from typing import Any
from uuid import UUID

import httpx

from taxonomy.application.errors import MembershipConfigurationError, MembershipUnavailable
from taxonomy.domain.errors import TeamNotInCatalog

logger = logging.getLogger(__name__)


class CatalogMembership:
    def __init__(
        self,
        *,
        base_url: str,
        service_key: str,
        timeout_seconds: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.follows_redirects = False
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={"X-API-Key": service_key, "Accept": "application/json"},
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=self.follows_redirects,
            transport=transport,
        )

    async def covers(self, oid: str, team_id: UUID, countries: Set[str]) -> bool:
        # Repeated `country` parameters, ISO alpha-2 as the catalog stores them.
        params = httpx.QueryParams({"oid": oid, "country": sorted(countries)})
        try:
            response = await self._client.get(f"service/teams/{team_id}/coverage", params=params)
        except httpx.TimeoutException:
            logger.warning("Catalog coverage for team %s timed out", team_id)
            raise MembershipUnavailable("the data catalog did not answer in time") from None
        except httpx.TransportError as error:
            logger.warning("Catalog coverage for team %s failed: %s", team_id, type(error).__name__)
            raise MembershipUnavailable("the data catalog could not be reached") from None
        return self._answer(response, team_id)

    def _answer(self, response: httpx.Response, team_id: UUID) -> bool:
        status = response.status_code
        if status == 200:
            covers = _covers(response)
            if covers is None:
                logger.error("Catalog coverage answer for team %s broke the contract", team_id)
                raise MembershipConfigurationError("the data catalog's answer is not a coverage")
            return covers
        if status == 404:
            raise TeamNotInCatalog(team_id)
        if status in (401, 403):
            logger.error(
                "The data catalog refused the service key (%s): check "
                "TAXONOMY_CATALOG_SERVICE_KEY and the service account's capability",
                status,
            )
            raise MembershipConfigurationError(
                f"the data catalog refused the service account ({status})"
            )
        if status >= 500 or status == 429:
            logger.warning("Catalog coverage for team %s answered %s", team_id, status)
            raise MembershipUnavailable(f"the data catalog answered {status}")
        logger.error("Unexpected catalog coverage answer for team %s: %s", team_id, status)
        raise MembershipConfigurationError(f"unexpected data catalog answer ({status})")

    async def aclose(self) -> None:
        await self._client.aclose()


def _covers(response: httpx.Response) -> bool | None:
    try:
        body: Any = response.json()
    except ValueError:
        return None
    covers = body.get("covers") if isinstance(body, dict) else None
    return covers if isinstance(covers, bool) else None
