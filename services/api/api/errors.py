"""One error shape for the frontend: {"detail": {"code": ..., "message": ...}}."""

from fastapi import HTTPException, status


def api_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code, detail={"code": code, "message": message})


def not_found(what: str = "Not found.") -> HTTPException:
    """Used for missing records and for other tenants' records alike, so a record's
    existence in another tenant never leaks (CLAUDE §4)."""
    return api_error(status.HTTP_404_NOT_FOUND, "not_found", what)


UNAUTHENTICATED = "unauthenticated"
FORBIDDEN = "forbidden"
