from tests.conftest import ALICE, entry


def create(client, **kw):
    r = client.post("/entries", json=entry(**kw), headers=ALICE)
    assert r.status_code == 201, r.text
    return r.json()["entry"]


def reverse(client, entry_id, reason="typo"):
    return client.post(f"/entries/{entry_id}/reverse", json={"reason": reason}, headers=ALICE)


def usd_balance(client):
    return client.get("/clients/NB-001/balance", headers=ALICE).json()["balances"].get("USD")


def test_reverse_restores_balance(client):
    create(client, external_id="K", amount="50.00")
    e = create(client, external_id="X", amount="100.00")
    assert usd_balance(client) == "150.00"
    r = reverse(client, e["id"])
    assert r.status_code == 201
    rev = r.json()["entry"]
    assert rev["reverses_id"] == e["id"]
    assert rev["amount"] == "-100.00"
    assert rev["reason"] == "typo"
    assert usd_balance(client) == "50.00"


def test_reverse_twice_conflicts(client):
    e = create(client)
    assert reverse(client, e["id"]).status_code == 201
    assert reverse(client, e["id"]).status_code == 409


def test_reversing_a_reversal_is_invalid(client):
    e = create(client)
    rev = reverse(client, e["id"]).json()["entry"]
    assert reverse(client, rev["id"]).status_code == 422


def test_reverse_requires_reason(client):
    e = create(client)
    assert client.post(f"/entries/{e['id']}/reverse", json={}, headers=ALICE).status_code == 422


def test_reverse_unknown_entry_404(client):
    assert reverse(client, 999999).status_code == 404


def test_original_entry_unchanged_after_reversal(client):
    e = create(client)
    reverse(client, e["id"])
    entries = client.get("/clients/NB-001/entries", headers=ALICE).json()["entries"]
    orig = next(x for x in entries if x["id"] == e["id"])
    assert orig["amount"] == "100.00"
    assert len(entries) == 2


def test_audit_records_create_import_reverse_by_alice(client):
    e = create(client, external_id="A-1")
    imp = client.post("/imports", json={"rows": [entry(external_id="A-2", amount="5.00")]},
                      headers=ALICE)
    assert imp.status_code == 200
    reverse(client, e["id"])

    r = client.get("/audit", headers=ALICE)
    assert r.status_code == 200
    events = r.json()["events"]
    assert len(events) >= 3
    for ev in events:
        assert set(("actor", "action", "target", "detail", "at")) <= set(ev)
    # newest first
    ats = [ev["at"] for ev in events]
    assert ats == sorted(ats, reverse=True)
    assert "revers" in events[0]["action"]
    top = events[:3]  # our three writes, newest first: reverse, import, create
    assert "import" in top[1]["action"]
    assert "revers" not in top[2]["action"] and "import" not in top[2]["action"]
    assert all(ev["actor"] == "alice" for ev in top)


def test_audit_limit(client):
    for i in range(3):
        create(client, external_id=f"L-{i}", amount=f"{i + 1}.00")
    events = client.get("/audit?limit=2", headers=ALICE).json()["events"]
    assert len(events) == 2


def test_rejected_entry_writes_no_audit(client):
    before = len(client.get("/audit", headers=ALICE).json()["events"])
    client.post("/entries", json=entry(amount="-1.00"), headers=ALICE)
    assert len(client.get("/audit", headers=ALICE).json()["events"]) == before
