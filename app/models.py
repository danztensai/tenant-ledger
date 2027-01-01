"""Tables. Entries and audit events are append-only: nothing updates or deletes them."""
from datetime import date, datetime, timezone

from sqlalchemy import JSON, BigInteger, Date, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # stored as naive UTC


class Base(DeclarativeBase):
    pass


class Firm(Base):
    __tablename__ = "firms"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)


class ApiKey(Base):
    __tablename__ = "api_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)  # sha256 hex, never the raw key
    firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    role: Mapped[str] = mapped_column(String(16))  # write | read | support
    owner: Mapped[str] = mapped_column(String(64))  # the person using the key -> audit actor


class Entry(Base):
    __tablename__ = "entries"
    __table_args__ = (
        # Per firm, not global: a global unique would leak that another firm used an id.
        UniqueConstraint("firm_id", "external_id", name="uq_entry_firm_external_id"),
        Index("ix_entries_firm_client_date", "firm_id", "client_ref", "effective_date"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    client_ref: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(16))  # deposit | withdrawal | fee
    amount_minor: Mapped[int] = mapped_column(BigInteger)  # signed cents: deposit +, withdrawal/fee -
    currency: Mapped[str] = mapped_column(String(3))
    effective_date: Mapped[date] = mapped_column(Date)
    external_id: Mapped[str] = mapped_column(String(128))
    # UNIQUE: an entry can be reversed at most once, even under concurrent requests.
    reverses_id: Mapped[int | None] = mapped_column(ForeignKey("entries.id"), unique=True)
    reason: Mapped[str | None] = mapped_column(String(500))
    possible_duplicate_of: Mapped[int | None] = mapped_column(ForeignKey("entries.id"))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_firm_id", "firm_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(32))
    target: Mapped[str] = mapped_column(String(128))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PeriodClose(Base):
    """Append-only: each row moves a firm's closed-through date forward. Latest row wins."""
    __tablename__ = "period_closes"
    __table_args__ = (Index("ix_period_closes_firm", "firm_id", "closed_through"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    closed_through: Mapped[date] = mapped_column(Date)
    closed_by: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class BalanceSnapshot(Base):
    """Balance per client+currency at a closed period's end. Safe to cache: a closed period can never change."""
    __tablename__ = "balance_snapshots"
    __table_args__ = (
        UniqueConstraint("firm_id", "client_ref", "currency", "as_of", name="uq_snapshot"),
        Index("ix_snapshots_lookup", "firm_id", "client_ref", "as_of"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    firm_id: Mapped[int] = mapped_column(ForeignKey("firms.id"))
    client_ref: Mapped[str] = mapped_column(String(64))
    currency: Mapped[str] = mapped_column(String(3))
    as_of: Mapped[date] = mapped_column(Date)
    balance_minor: Mapped[int] = mapped_column(BigInteger)
