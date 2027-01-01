"""Ledger rules. Every function takes the caller's Principal and filters by its firm_id.

Entries are append-only: corrections are new reversal entries, never edits or deletes.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import case, exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app import audit
from app.auth import Principal
from app.models import AuditEvent, BalanceSnapshot, Entry, PeriodClose
from app.schemas import EntryIn, format_minor, utc_today

SIGN = {"deposit": 1, "withdrawal": -1, "fee": -1}


class LedgerError(Exception):
    pass


class NotFound(LedgerError):
    pass


class Conflict(LedgerError):
    pass


class Invalid(LedgerError):
    pass


@dataclass
class RecordResult:
    entry: Entry
    created: bool
    warnings: list[dict] = field(default_factory=list)


def _not_reversed():
    rev = aliased(Entry)
    return ~exists().where(rev.reverses_id == Entry.id)


def _flag_open():
    """Flagged possible duplicate, unresolved: neither it nor the entry it matches has been reversed."""
    rev = aliased(Entry)
    return Entry.possible_duplicate_of.is_not(None) & _not_reversed() & ~exists().where(
        rev.reverses_id == Entry.possible_duplicate_of)


def _same_data(e: Entry, data: EntryIn) -> bool:
    return (e.client_ref, e.type, e.amount_minor, e.currency, e.effective_date) == (
        data.client_ref, data.type, SIGN[data.type] * data.amount_minor, data.currency, data.effective_date)


def _by_external_id(session: Session, firm_id: int, external_id: str) -> Entry | None:
    return session.scalar(select(Entry).where(Entry.firm_id == firm_id, Entry.external_id == external_id))


def _existing_result(existing: Entry, data: EntryIn) -> RecordResult:
    if not _same_data(existing, data):
        raise Conflict(f"external_id {data.external_id!r} already recorded with different data (entry {existing.id})")
    return RecordResult(existing, created=False)


def _find_lookalike(session: Session, firm_id: int, data: EntryIn, amount_minor: int) -> Entry | None:
    """Same money movement under a different external_id, not a reversal, not already reversed."""
    return session.scalar(
        select(Entry).where(
            Entry.firm_id == firm_id,
            Entry.client_ref == data.client_ref,
            Entry.type == data.type,
            Entry.amount_minor == amount_minor,
            Entry.currency == data.currency,
            Entry.effective_date == data.effective_date,
            Entry.reverses_id.is_(None),
            _not_reversed(),
        ).order_by(Entry.id).limit(1)
    )


def sums_through(session: Session, firm_id: int, client_ref: str, as_of: date) -> dict[str, int]:
    """Balance per currency (cents) for entries dated <= as_of.

    Starts from the latest period-close snapshot on or before as_of, then adds only the entries
    after it — so the cost grows with activity since the last close, not with the client's whole
    history. Correct because nothing can be posted into a closed period (see record_entry).
    """
    snap_date = session.scalar(select(func.max(BalanceSnapshot.as_of)).where(
        BalanceSnapshot.firm_id == firm_id, BalanceSnapshot.client_ref == client_ref,
        BalanceSnapshot.as_of <= as_of))
    totals: dict[str, int] = {}
    entry_filter = [Entry.firm_id == firm_id, Entry.client_ref == client_ref, Entry.effective_date <= as_of]
    if snap_date is not None:
        totals = dict(session.execute(select(BalanceSnapshot.currency, BalanceSnapshot.balance_minor).where(
            BalanceSnapshot.firm_id == firm_id, BalanceSnapshot.client_ref == client_ref,
            BalanceSnapshot.as_of == snap_date)).all())
        entry_filter.append(Entry.effective_date > snap_date)
    for cur, total in session.execute(
            select(Entry.currency, func.sum(Entry.amount_minor)).where(*entry_filter).group_by(Entry.currency)):
        totals[cur] = totals.get(cur, 0) + total
    return totals


def _balance_minor(session: Session, firm_id: int, client_ref: str, currency: str) -> int:
    return sums_through(session, firm_id, client_ref, utc_today()).get(currency, 0)


def _negative_balance_warning(session: Session, firm_id: int, client_ref: str, currency: str) -> list[dict]:
    bal = _balance_minor(session, firm_id, client_ref, currency)
    return [{"code": "negative_balance", "currency": currency, "balance": format_minor(bal)}] if bal < 0 else []


def closed_through(session: Session, firm_id: int) -> date | None:
    return session.scalar(select(func.max(PeriodClose.closed_through)).where(PeriodClose.firm_id == firm_id))


def close_period(session: Session, principal: Principal, through: date) -> date:
    """Lock every date up to and including `through`. Only moves forward; no reopening via the API."""
    if through >= utc_today():
        raise Invalid("can only close periods that have ended (date must be before today)")
    current = closed_through(session, principal.firm_id)
    if current is not None and through <= current:
        raise Conflict(f"already closed through {current.isoformat()}")
    session.add(PeriodClose(firm_id=principal.firm_id, closed_through=through, closed_by=principal.owner))
    rows = session.execute(
        select(Entry.client_ref, Entry.currency, func.sum(Entry.amount_minor))
        .where(Entry.firm_id == principal.firm_id, Entry.effective_date <= through)
        .group_by(Entry.client_ref, Entry.currency)).all()
    session.add_all(BalanceSnapshot(firm_id=principal.firm_id, client_ref=ref, currency=cur, as_of=through,
                                    balance_minor=total) for ref, cur, total in rows)
    audit.record(session, principal, "close_period", f"period:{through.isoformat()}",
                 {"previous": current.isoformat() if current else None, "snapshots": len(rows)})
    return through


def record_entry(session: Session, principal: Principal, data: EntryIn, via: str = "api") -> RecordResult:
    existing = _by_external_id(session, principal.firm_id, data.external_id)
    if existing is not None:
        return _existing_result(existing, data)  # a re-sent, already-recorded row is still just a duplicate

    locked = closed_through(session, principal.firm_id)
    if locked is not None and data.effective_date <= locked:
        raise Invalid(f"period closed through {locked.isoformat()}; post the correction in the current period")

    amount_minor = SIGN[data.type] * data.amount_minor
    lookalike = _find_lookalike(session, principal.firm_id, data, amount_minor)
    entry = Entry(
        firm_id=principal.firm_id, client_ref=data.client_ref, type=data.type, amount_minor=amount_minor,
        currency=data.currency, effective_date=data.effective_date, external_id=data.external_id,
        possible_duplicate_of=lookalike.id if lookalike else None, created_by=principal.owner,
    )
    try:
        with session.begin_nested():
            session.add(entry)
            session.flush()
    except IntegrityError:
        # Lost a race with an identical external_id (the UNIQUE constraint is the real guarantee).
        existing = _by_external_id(session, principal.firm_id, data.external_id)
        if existing is None:
            raise
        return _existing_result(existing, data)

    warnings = []
    if lookalike:
        warnings.append({"code": "possible_duplicate", "entry_id": lookalike.id})
    warnings += _negative_balance_warning(session, principal.firm_id, entry.client_ref, entry.currency)
    audit.record(session, principal, "create_entry", f"entry:{entry.id}",
                 {"external_id": entry.external_id, "client_ref": entry.client_ref, "via": via})
    return RecordResult(entry, created=True, warnings=warnings)


def reverse_entry(session: Session, principal: Principal, entry_id: int, reason: str) -> Entry:
    original = session.scalar(select(Entry).where(Entry.id == entry_id, Entry.firm_id == principal.firm_id))
    if original is None:
        raise NotFound("entry not found")
    if original.reverses_id is not None:
        raise Invalid("a reversal cannot be reversed; record a new entry instead")
    if session.scalar(select(Entry.id).where(Entry.reverses_id == original.id)) is not None:
        raise Conflict("entry already reversed")
    locked = closed_through(session, principal.firm_id)
    if locked is not None and utc_today() <= locked:
        raise Invalid("today falls inside a closed period; cannot post the reversal")  # defensive: clock skew

    reversal = Entry(
        firm_id=principal.firm_id, client_ref=original.client_ref, type=original.type,
        amount_minor=-original.amount_minor, currency=original.currency,
        effective_date=utc_today(),  # posted today: balances already reported never change
        external_id=f"reversal-of-{original.id}", reverses_id=original.id, reason=reason,
        created_by=principal.owner,
    )
    try:
        with session.begin_nested():
            session.add(reversal)
            session.flush()
    except IntegrityError:
        if session.scalar(select(Entry.id).where(Entry.reverses_id == original.id)) is not None:
            raise Conflict("entry already reversed")
        raise
    audit.record(session, principal, "reverse_entry", f"entry:{original.id}",
                 {"reversal_id": reversal.id, "reason": reason})
    return reversal


# ---------- reads ----------

def _client_filter(principal: Principal, client_ref: str):
    return (Entry.firm_id == principal.firm_id, Entry.client_ref == client_ref)


def require_client(session: Session, principal: Principal, client_ref: str) -> None:
    """Unknown client and another firm's client look the same: 404."""
    if session.scalar(select(Entry.id).where(*_client_filter(principal, client_ref)).limit(1)) is None:
        raise NotFound("client not found")


def list_entries(session: Session, principal: Principal, client_ref: str) -> list[Entry]:
    require_client(session, principal, client_ref)
    return list(session.scalars(select(Entry).where(*_client_filter(principal, client_ref))
                                .order_by(Entry.effective_date, Entry.id)))


def balances(session: Session, principal: Principal, client_ref: str, as_of: date) -> dict[str, str]:
    require_client(session, principal, client_ref)
    totals = sums_through(session, principal.firm_id, client_ref, as_of)
    return {cur: format_minor(totals[cur]) for cur in sorted(totals)}


def monthly_summary(session: Session, principal: Principal, client_ref: str, start: date, end: date) -> dict:
    """[start, end) month. Inflows/outflows/fees count original entries (outflows & fees positive);
    corrections appear as a separate signed `reversals` line, so no bucket ever goes negative."""
    require_client(session, principal, client_ref)
    base = _client_filter(principal, client_ref)
    opening = sums_through(session, principal.firm_id, client_ref, start - timedelta(days=1))
    kind = case((Entry.reverses_id.is_not(None), "reversal"), else_=Entry.type)
    period = session.execute(
        select(Entry.currency, kind, func.sum(Entry.amount_minor))
        .where(*base, Entry.effective_date >= start, Entry.effective_date < end)
        .group_by(Entry.currency, kind)).all()
    by_cur: dict[str, dict[str, int]] = {}
    for cur, typ, total in period:
        by_cur.setdefault(cur, {})[typ] = total
    out = {}
    for cur in sorted(set(opening) | set(by_cur)):
        t = by_cur.get(cur, {})
        inflows, outflows, fees = t.get("deposit", 0), -t.get("withdrawal", 0), -t.get("fee", 0)
        reversals = t.get("reversal", 0)  # signed: corrections posted this month
        net = inflows - outflows - fees + reversals
        open_ = opening.get(cur, 0)
        out[cur] = {k: format_minor(v) for k, v in {
            "opening": open_, "inflows": inflows, "outflows": outflows, "fees": fees, "reversals": reversals,
            "net_change": net, "closing": open_ + net}.items()}
    return out


def overview(session: Session, principal: Principal, client_ref: str) -> dict:
    """Support view: an allowlist built from aggregates only — never from entry rows."""
    require_client(session, principal, client_ref)
    base = _client_filter(principal, client_ref)
    count, last = session.execute(select(func.count(Entry.id), func.max(Entry.effective_date)).where(*base)).one()
    under_review = session.scalar(select(exists().where(
        *base, _flag_open())))
    return {
        "client_ref": client_ref,
        "balances": balances(session, principal, client_ref, utc_today()),
        "last_activity_date": last.isoformat() if last else None,
        "entry_count": count,
        "under_review": bool(under_review),
    }


def reconcile(session: Session, principal: Principal, client_ref: str, currency: str,
              custodian_minor: int, as_of: date) -> dict:
    """Compare our balance with the custodian's figure; open lookalike flags help explain a gap."""
    require_client(session, principal, client_ref)
    base = (*_client_filter(principal, client_ref), Entry.currency == currency)
    ours = sums_through(session, principal.firm_id, client_ref, as_of).get(currency, 0)
    flags = session.scalar(select(func.count(Entry.id)).where(*base, Entry.effective_date <= as_of, _flag_open()))
    diff = ours - custodian_minor
    return {
        "client_ref": client_ref, "currency": currency, "as_of": as_of.isoformat(),
        "ledger_balance": format_minor(ours), "custodian_balance": format_minor(custodian_minor),
        "difference": format_minor(diff), "matches": diff == 0, "open_possible_duplicates": flags,
    }


def open_flags(session: Session, principal: Principal) -> list[Entry]:
    """Possible duplicates not yet resolved (resolving = reversing the duplicate)."""
    return list(session.scalars(select(Entry).where(
        Entry.firm_id == principal.firm_id, _flag_open()).order_by(Entry.id)))


def audit_events(session: Session, principal: Principal, limit: int) -> list[AuditEvent]:
    return list(session.scalars(select(AuditEvent).where(AuditEvent.firm_id == principal.firm_id)
                                .order_by(AuditEvent.id.desc()).limit(limit)))
