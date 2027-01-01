"""Audit trail. Written in the CALLER's transaction, so the change and its audit row commit together or not at all."""
from sqlalchemy.orm import Session

from app.models import AuditEvent


def record(session: Session, principal, action: str, target: str, detail: dict | None = None) -> None:
    session.add(AuditEvent(firm_id=principal.firm_id, actor=principal.owner, action=action,
                           target=target, detail=detail or {}))
