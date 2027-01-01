"""Reconciliation: catch a wrong balance before the client does (problem 2)."""
from tests.conftest import ALICE, BOB, CAROL, SAM, entry


def rec(client, body, headers=ALICE, ref="NB-001"):
    return client.post(f"/clients/{ref}/reconcile", json=body, headers=headers)


def test_matching_balance(client):
    client.post("/entries", json=entry(amount="100.00"), headers=ALICE)
    r = rec(client, {"currency": "USD", "custodian_balance": "100.00"}, headers=BOB)
    assert r.status_code == 200
    assert r.json()["matches"] is True and r.json()["difference"] == "0.00"


def test_mismatch_points_at_possible_duplicate(client):
    client.post("/entries", json=entry(external_id="A"), headers=ALICE)
    client.post("/entries", json=entry(external_id="B"), headers=ALICE)  # lookalike, flagged
    body = rec(client, {"currency": "USD", "custodian_balance": "100.00"}).json()
    assert body == {**body, "ledger_balance": "200.00", "difference": "100.00",
                    "matches": False, "open_possible_duplicates": 1}


def test_as_of_and_negative_custodian_balance(client):
    client.post("/entries", json=entry(external_id="A", effective_date="2026-03-01"), headers=ALICE)
    client.post("/entries", json=entry(external_id="W", type="withdrawal", amount="150.00",
                                       effective_date="2026-04-01"), headers=ALICE)
    r = rec(client, {"currency": "USD", "custodian_balance": "-50.00", "as_of": "2026-04-30"})
    assert r.json()["matches"] is True
    r = rec(client, {"currency": "USD", "custodian_balance": "100.00", "as_of": "2026-03-31"})
    assert r.json()["matches"] is True


def test_validation_roles_and_isolation(client):
    client.post("/entries", json=entry(), headers=ALICE)
    assert rec(client, {"currency": "USD", "custodian_balance": "1.005"}).status_code == 422
    assert rec(client, {"currency": "XYZ", "custodian_balance": "1.00"}).status_code == 422
    assert rec(client, {"currency": "USD", "custodian_balance": "1.00"}, headers=SAM).status_code == 403
    assert rec(client, {"currency": "USD", "custodian_balance": "1.00"}, headers=CAROL).status_code == 404
