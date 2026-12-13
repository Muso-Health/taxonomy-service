from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from taxonomy.application.errors import (
    ConcurrentChange,
    MembershipConfigurationError,
    MembershipUnavailable,
    NotAuthorized,
    NotFoundError,
    ProfileIncoherent,
)
from taxonomy.domain.errors import Conflict, Forbidden, Invalid, NotFound, VersionAlreadyOpen


class NotAuthenticated(Exception):
    """401. `scheme`: the WWW-Authenticate challenge (Bearer: Entra; ApiKey: /service)."""

    def __init__(self, detail: str, *, scheme: str = "Bearer") -> None:
        super().__init__(detail)
        self.detail = detail
        self.scheme = scheme


async def _not_authenticated(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, NotAuthenticated)
    return JSONResponse(
        {"detail": exc.detail}, status_code=401, headers={"WWW-Authenticate": exc.scheme}
    )


def _status(code: int) -> Callable[[Request, Exception], Awaitable[JSONResponse]]:
    async def handle(request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=code)

    return handle


async def _version_already_open(request: Request, exc: Exception) -> JSONResponse:
    """409 naming the open version (null when unknown), for the editor to open it instead."""
    assert isinstance(exc, VersionAlreadyOpen)
    open_version = (
        {"version": exc.version, "status": exc.status} if exc.version is not None else None
    )
    return JSONResponse({"detail": str(exc), "open_version": open_version}, status_code=409)


async def _membership_misconfigured(request: Request, exc: Exception) -> JSONResponse:
    # The cause (logged by the adapter) is for operators, not callers.
    return JSONResponse(
        {"detail": "team membership could not be checked with the data catalog"},
        status_code=502,
    )


async def _membership_unavailable(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        {"detail": f"team membership is temporarily unavailable: {exc}"},
        status_code=503,
        headers={"Retry-After": "5"},
    )


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(NotAuthenticated, _not_authenticated)
    app.add_exception_handler(Invalid, _status(422))
    app.add_exception_handler(Conflict, _status(409))
    app.add_exception_handler(VersionAlreadyOpen, _version_already_open)
    app.add_exception_handler(NotFound, _status(404))
    app.add_exception_handler(Forbidden, _status(403))
    app.add_exception_handler(NotAuthorized, _status(403))
    app.add_exception_handler(ConcurrentChange, _status(409))
    app.add_exception_handler(ProfileIncoherent, _status(409))
    app.add_exception_handler(MembershipConfigurationError, _membership_misconfigured)
    app.add_exception_handler(MembershipUnavailable, _membership_unavailable)
    app.add_exception_handler(NotFoundError, _status(404))
