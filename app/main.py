"""Tenant Ledger API — multi-tenant, append-only money ledger.

Firm and actor always come from the X-API-Key header (see app.auth), never from the body.
"""
import os
from contextlib import asynccontextmanager
from datetime import date

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app import audit, ledger
from app.auth import Principal, get_session, require
from app.db import make_engine, make_session_factory
from app.models import Base
from app.schemas import ClosePeriodIn, EntryIn, ImportIn, ReconcileIn, ReverseIn, entry_out, utc_today
from app.seed import seed

WRITE = require("write")
READ = require("write", "read")
ANY = require("write", "read", "support")


def create_app(database_url: str | None = None) -> FastAPI:
    url = database_url or os.environ.get("DATABASE_URL", "sqlite:///./ledger.db")
    engine = make_engine(url)
    session_factory = make_session_factory(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        Base.metadata.create_all(engine)
        with session_factory() as s:
            seed(s)
            s.commit()
        yield
        engine.dispose()

    app = FastAPI(title="Tenant Ledger", version="1.0.0", lifespan=lifespan)
    app.state.session_factory = session_factory

    @app.exception_handler(ledger.NotFound)
    def _not_found(_: Request, exc: Exception):
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(ledger.Conflict)
    def _conflict(_: Request, exc: Exception):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(ledger.Invalid)
    def _invalid(_: Request, exc: Exception):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.post("/entries", status_code=201)
    def create_entry(data: EntryIn, p: Principal = Depends(WRITE), s: Session = Depends(get_session)):
        result = ledger.record_entry(s, p, data)
        s.commit()
        body = {"entry": entry_out(result.entry), "warnings": result.warnings}
        return body if result.created else JSONResponse(status_code=200, content=body)

    @app.post("/imports")
    def import_rows(data: ImportIn, p: Principal = Depends(WRITE), s: Session = Depends(get_session)):
        """Each row succeeds or fails on its own; good rows are saved, bad rows reported."""
        report = {"accepted": 0, "duplicates": 0, "conflicts": 0, "possible_duplicates": [], "rejected": []}
        for i, row in enumerate(data.rows):
            ext = row.get("external_id") if isinstance(row, dict) else None
            try:
                entry = EntryIn.model_validate(row)
            except ValidationError as e:
                errors = [f"{'.'.join(str(x) for x in err['loc']) or 'row'}: {err['msg']}" for err in e.errors()]
                report["rejected"].append({"row": i, "external_id": ext, "errors": errors})
                continue
            try:
                with s.begin_nested():  # savepoint per row
                    result = ledger.record_entry(s, p, entry, via="import")
            except ledger.Conflict as e:
                report["conflicts"] += 1
                report["rejected"].append({"row": i, "external_id": ext, "errors": [str(e)]})
                continue
            except ledger.Invalid as e:  # e.g. dated inside a closed period
                report["rejected"].append({"row": i, "external_id": ext, "errors": [str(e)]})
                continue
            if not result.created:
                report["duplicates"] += 1
                continue
            report["accepted"] += 1
            for w in result.warnings:
                if w["code"] == "possible_duplicate":
                    report["possible_duplicates"].append(
                        {"row": i, "external_id": ext, "matches_entry_id": w["entry_id"]})
        audit.record(s, p, "import", "import", {k: (len(v) if isinstance(v, list) else v) for k, v in report.items()})
        s.commit()
        return report

    @app.post("/entries/{entry_id}/reverse", status_code=201)
    def reverse(entry_id: int, data: ReverseIn, p: Principal = Depends(WRITE), s: Session = Depends(get_session)):
        reversal = ledger.reverse_entry(s, p, entry_id, data.reason)
        warnings = ledger._negative_balance_warning(s, p.firm_id, reversal.client_ref, reversal.currency)
        s.commit()
        return {"entry": entry_out(reversal), "warnings": warnings}

    @app.get("/clients/{client_ref}/entries")
    def client_entries(client_ref: str, p: Principal = Depends(READ), s: Session = Depends(get_session)):
        return {"client_ref": client_ref, "entries": [entry_out(e) for e in ledger.list_entries(s, p, client_ref)]}

    @app.get("/clients/{client_ref}/balance")
    def client_balance(client_ref: str, as_of: date | None = None,
                       p: Principal = Depends(READ), s: Session = Depends(get_session)):
        as_of = as_of or utc_today()
        return {"client_ref": client_ref, "as_of": as_of.isoformat(),
                "balances": ledger.balances(s, p, client_ref, as_of)}

    @app.get("/clients/{client_ref}/summary")
    def client_summary(client_ref: str, month: str = Query(pattern=r"^(19|20)\d{2}-(0[1-9]|1[0-2])$"),
                       p: Principal = Depends(READ), s: Session = Depends(get_session)):
        y, m = map(int, month.split("-"))
        start, end = date(y, m, 1), date(y + (m == 12), m % 12 + 1, 1)
        return {"client_ref": client_ref, "month": month,
                "currencies": ledger.monthly_summary(s, p, client_ref, start, end)}

    @app.post("/clients/{client_ref}/reconcile")
    def client_reconcile(client_ref: str, data: ReconcileIn, p: Principal = Depends(READ),
                         s: Session = Depends(get_session)):
        """Read-only check: does our balance match the custodian's statement?"""
        return ledger.reconcile(s, p, client_ref, data.currency, int(data.custodian_balance * 100),
                                data.as_of or utc_today())

    @app.get("/clients/{client_ref}/overview")
    def client_overview(client_ref: str, p: Principal = Depends(ANY), s: Session = Depends(get_session)):
        """Minimal view for support staff; every support lookup is audited."""
        try:
            data = ledger.overview(s, p, client_ref)
        except ledger.NotFound:
            if p.role == "support":
                audit.record(s, p, "view_overview", f"client:{client_ref}", {"found": False})
                s.commit()
            raise
        if p.role == "support":
            audit.record(s, p, "view_overview", f"client:{client_ref}", {"found": True})
            s.commit()
        return data

    @app.get("/periods")
    def periods(p: Principal = Depends(READ), s: Session = Depends(get_session)):
        locked = ledger.closed_through(s, p.firm_id)
        return {"closed_through": locked.isoformat() if locked else None}

    @app.post("/periods/close", status_code=201)
    def close_period(data: ClosePeriodIn, p: Principal = Depends(WRITE), s: Session = Depends(get_session)):
        """After closing, balances and summaries up to that date can never change again."""
        through = ledger.close_period(s, p, data.through)
        s.commit()
        return {"closed_through": through.isoformat()}

    @app.get("/flags")
    def flags(p: Principal = Depends(READ), s: Session = Depends(get_session)):
        return {"entries": [entry_out(e) for e in ledger.open_flags(s, p)]}

    @app.get("/audit")
    def audit_log(limit: int = Query(100, ge=1, le=1000), p: Principal = Depends(READ),
                  s: Session = Depends(get_session)):
        return {"events": [{"actor": e.actor, "action": e.action, "target": e.target, "detail": e.detail,
                            "at": e.at.isoformat() + "Z"} for e in ledger.audit_events(s, p, limit)]}

    return app


app = create_app()
