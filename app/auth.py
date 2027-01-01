"""API key -> Principal(firm, role, person). The firm NEVER comes from the request body.

Fails closed: missing/unknown key -> 401, role not allowed -> 403.
"""
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ApiKey
from app.seed import hash_key

ROLES = {"write", "read", "support"}


@dataclass(frozen=True)
class Principal:
    firm_id: int
    role: str
    owner: str


def get_session(request: Request):
    session: Session = request.app.state.session_factory()
    try:
        yield session
    finally:
        session.close()  # anything not explicitly committed is rolled back


def principal_for_key(session: Session, raw_key: str) -> Principal | None:
    key = session.scalar(select(ApiKey).where(ApiKey.key_hash == hash_key(raw_key)))
    if key is None or key.role not in ROLES:
        return None
    return Principal(firm_id=key.firm_id, role=key.role, owner=key.owner)


def current_principal(
    x_api_key: str | None = Header(default=None),
    session: Session = Depends(get_session),
) -> Principal:
    principal = principal_for_key(session, x_api_key) if x_api_key else None
    if principal is None:
        raise HTTPException(status_code=401, detail="missing or invalid API key")
    return principal


def require(*roles: str):
    def dependency(principal: Principal = Depends(current_principal)) -> Principal:
        if principal.role not in roles:
            raise HTTPException(status_code=403, detail="not allowed for this role")
        return principal

    return dependency
