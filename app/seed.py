"""Demo firms and per-person API keys (printed in the README). Idempotent."""
import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ApiKey, Firm

DEMO = {
    "Northbridge Advisory": [("alice-write", "write", "alice"), ("bob-read", "read", "bob"), ("sam-support", "support", "sam")],
    "Eastgate Partners": [("carol-write", "write", "carol")],
}


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def seed(session: Session) -> None:
    if session.scalar(select(Firm.id).limit(1)) is not None:
        return
    for firm_name, keys in DEMO.items():
        firm = Firm(name=firm_name)
        session.add(firm)
        session.flush()
        for raw, role, owner in keys:
            session.add(ApiKey(key_hash=hash_key(raw), firm_id=firm.id, role=role, owner=owner))
