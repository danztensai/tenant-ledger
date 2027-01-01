"""Balance snapshots at period close (problem 6: reports slow on large clients).

Key property: closing a period must never change any number — it only changes how they are computed.
"""
from sqlalchemy import update

from app.models import BalanceSnapshot
from tests.conftest import ALICE, entry

MONTHS = ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05"]
DATES = ["2026-01-31", "2026-02-15", "2026-02-28", "2026-03-31", "2026-04-10", "2026-05-31"]


def seed_history(client):
    rows = [
        entry(external_id="D1", amount="1000.00", effective_date="2026-01-05"),
        entry(external_id="W1", type="withdrawal", amount="120.50", effective_date="2026-01-20"),
        entry(external_id="F1", type="fee", amount="9.99", effective_date="2026-02-01"),
        entry(external_id="G1", amount="300.00", currency="GBP", effective_date="2026-02-14"),
        entry(external_id="D2", amount="250.00", effective_date="2026-03-03"),
        entry(external_id="D3", amount="75.25", effective_date="2026-04-07"),
        entry(external_id="G2", type="withdrawal", amount="50.00", currency="GBP", effective_date="2026-05-02"),
    ]
    ids = {}
    for r in rows:
        ids[r["external_id"]] = client.post("/entries", json=r, headers=ALICE).json()["entry"]["id"]
    client.post(f"/entries/{ids['W1']}/reverse", json={"reason": "wrong amount"}, headers=ALICE)


def snapshot_of_reports(client):
    get = lambda path: client.get(path, headers=ALICE).json()
    return {
        "balances": {d: get(f"/clients/NB-001/balance?as_of={d}")["balances"] for d in DATES},
        "summaries": {m: get(f"/clients/NB-001/summary?month={m}")["currencies"] for m in MONTHS},
        "reconcile": client.post("/clients/NB-001/reconcile", json={"currency": "USD", "custodian_balance": "0.00",
                                 "as_of": "2026-04-30"}, headers=ALICE).json()["ledger_balance"],
    }


def test_closing_periods_changes_no_numbers(client):
    seed_history(client)
    before = snapshot_of_reports(client)
    assert client.post("/periods/close", json={"through": "2026-02-28"}, headers=ALICE).status_code == 201
    assert snapshot_of_reports(client) == before
    assert client.post("/periods/close", json={"through": "2026-04-30"}, headers=ALICE).status_code == 201
    assert snapshot_of_reports(client) == before


def test_close_writes_one_snapshot_per_client_and_currency(client, app):
    seed_history(client)
    client.post("/periods/close", json={"through": "2026-02-28"}, headers=ALICE)
    with app.state.session_factory() as s:
        snaps = {(x.client_ref, x.currency): x.balance_minor for x in s.query(BalanceSnapshot).all()}
    assert snaps == {("NB-001", "USD"): 100000 - 12050 - 999, ("NB-001", "GBP"): 30000}


def test_reads_really_use_the_snapshot(client, app):
    """White-box: prove the fast path is taken (the snapshot value flows into the answer)."""
    seed_history(client)
    client.post("/periods/close", json={"through": "2026-02-28"}, headers=ALICE)
    with app.state.session_factory() as s:
        s.execute(update(BalanceSnapshot).where(BalanceSnapshot.currency == "GBP").values(balance_minor=1))
        s.commit()
    bal = client.get("/clients/NB-001/balance?as_of=2026-03-31", headers=ALICE).json()["balances"]
    assert bal["GBP"] == "0.01"  # came from the (tampered) snapshot, not a full re-sum


def test_dates_before_first_snapshot_use_full_history(client):
    seed_history(client)
    client.post("/periods/close", json={"through": "2026-03-31"}, headers=ALICE)
    bal = client.get("/clients/NB-001/balance?as_of=2026-01-31", headers=ALICE).json()["balances"]
    assert bal == {"USD": "879.50"}  # 1000.00 - 120.50; reversal is dated today, not January


def test_snapshot_is_audited(client):
    seed_history(client)
    client.post("/periods/close", json={"through": "2026-02-28"}, headers=ALICE)
    ev = client.get("/audit", headers=ALICE).json()["events"][0]
    assert ev["action"] == "close_period" and ev["detail"]["snapshots"] == 2


def test_entries_after_close_are_added_on_top_of_snapshot(client):
    seed_history(client)
    client.post("/periods/close", json={"through": "2026-02-28"}, headers=ALICE)
    client.post("/entries", json=entry(external_id="LATE-MAR", amount="10.00", effective_date="2026-03-20"),
                headers=ALICE)
    bal = client.get("/clients/NB-001/balance?as_of=2026-03-31", headers=ALICE).json()["balances"]
    # USD: 1000 - 120.50 - 9.99 (snapshot) + 250 + 10 = 1129.51
    assert bal == {"GBP": "300.00", "USD": "1129.51"}
    march = client.get("/clients/NB-001/summary?month=2026-03", headers=ALICE).json()["currencies"]["USD"]
    assert march["opening"] == "869.51" and march["closing"] == "1129.51"
