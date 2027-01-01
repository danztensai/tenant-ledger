"""Regression tests for issues found by the independent review checkpoint."""
import pytest

from app import audit as audit_mod
from tests.conftest import ALICE, SAM, entry


def test_reversal_id_prefix_is_reserved(client):
    r = client.post("/entries", json=entry(external_id="reversal-of-1"), headers=ALICE)
    assert r.status_code == 422


def test_entry_stays_reversible(client):
    e = client.post("/entries", json=entry(), headers=ALICE).json()["entry"]
    client.post("/entries", json=entry(external_id="X2", amount="5.00"), headers=ALICE)
    r = client.post(f"/entries/{e['id']}/reverse", json={"reason": "wrong"}, headers=ALICE)
    assert r.status_code == 201


def test_support_miss_is_audited(client):
    assert client.get("/clients/NOPE/overview", headers=SAM).status_code == 404
    events = client.get("/audit", headers=ALICE).json()["events"]
    assert events[0]["actor"] == "sam" and events[0]["action"] == "view_overview"
    assert events[0]["detail"] == {"found": False}


def test_flag_resolved_when_original_is_reversed(client):
    orig = client.post("/entries", json=entry(external_id="A"), headers=ALICE).json()["entry"]
    client.post("/entries", json=entry(external_id="B"), headers=ALICE)
    assert len(client.get("/flags", headers=ALICE).json()["entries"]) == 1
    client.post(f"/entries/{orig['id']}/reverse", json={"reason": "duplicate"}, headers=ALICE)
    assert client.get("/flags", headers=ALICE).json()["entries"] == []


def test_entry_and_audit_are_atomic(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("audit store down")
    monkeypatch.setattr(audit_mod, "record", boom)
    with pytest.raises(RuntimeError):
        client.post("/entries", json=entry(), headers=ALICE)
    monkeypatch.undo()
    # No entry was saved without its audit row.
    assert client.get("/clients/NB-001/balance", headers=ALICE).status_code == 404


def test_unrealistic_month_is_422_not_500(client):
    client.post("/entries", json=entry(), headers=ALICE)
    assert client.get("/clients/NB-001/summary?month=0001-01", headers=ALICE).status_code == 422
