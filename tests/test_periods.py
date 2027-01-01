"""Period close: once closed, a period's balances and summaries can never change."""
from tests.conftest import ALICE, BOB, CAROL, entry


def close(client, through, headers=ALICE):
    return client.post("/periods/close", json={"through": through}, headers=headers)


def test_closed_period_rejects_backdated_entries(client):
    client.post("/entries", json=entry(external_id="Q1", effective_date="2026-03-15"), headers=ALICE)
    assert close(client, "2026-03-31").status_code == 201
    r = client.post("/entries", json=entry(external_id="LATE", effective_date="2026-03-20"), headers=ALICE)
    assert r.status_code == 422 and "period closed" in r.json()["detail"]
    q1 = client.get("/clients/NB-001/balance?as_of=2026-03-31", headers=ALICE).json()["balances"]
    assert q1 == {"USD": "100.00"}  # quarter-end balance unchanged


def test_open_period_still_accepts(client):
    close(client, "2026-03-31")
    r = client.post("/entries", json=entry(external_id="APR", effective_date="2026-04-01"), headers=ALICE)
    assert r.status_code == 201


def test_resent_row_is_still_a_duplicate_after_close(client):
    client.post("/entries", json=entry(external_id="Q1", effective_date="2026-03-15"), headers=ALICE)
    close(client, "2026-03-31")
    r = client.post("/entries", json=entry(external_id="Q1", effective_date="2026-03-15"), headers=ALICE)
    assert r.status_code == 200  # idempotent re-send, not an error


def test_import_rejects_rows_in_closed_period(client):
    close(client, "2026-03-31")
    rows = [entry(external_id="OLD", effective_date="2026-02-01"), entry(external_id="NEW", effective_date="2026-04-02")]
    rep = client.post("/imports", json={"rows": rows}, headers=ALICE).json()
    assert rep["accepted"] == 1
    assert rep["rejected"][0]["row"] == 0 and "period closed" in rep["rejected"][0]["errors"][0]


def test_reversal_of_closed_period_entry_posts_today(client):
    e = client.post("/entries", json=entry(external_id="Q1", effective_date="2026-03-15"), headers=ALICE).json()["entry"]
    close(client, "2026-03-31")
    r = client.post(f"/entries/{e['id']}/reverse", json={"reason": "wrong client"}, headers=ALICE)
    assert r.status_code == 201
    q1 = client.get("/clients/NB-001/balance?as_of=2026-03-31", headers=ALICE).json()["balances"]
    assert q1 == {"USD": "100.00"}  # Q1 as reported stays intact


def test_close_only_moves_forward_and_not_into_today(client):
    assert close(client, "2026-06-30").status_code == 201
    assert close(client, "2026-03-31").status_code == 409
    assert close(client, "2999-01-01").status_code == 422
    assert client.get("/periods", headers=BOB).json() == {"closed_through": "2026-06-30"}


def test_close_needs_write_role_and_is_per_firm_and_audited(client):
    assert close(client, "2026-03-31", headers=BOB).status_code == 403
    close(client, "2026-03-31")
    r = client.post("/entries", json=entry(external_id="E1", effective_date="2026-03-01"), headers=CAROL)
    assert r.status_code == 201  # other firm unaffected
    ev = client.get("/audit", headers=ALICE).json()["events"][0]
    assert ev["actor"] == "alice" and ev["action"] == "close_period"
