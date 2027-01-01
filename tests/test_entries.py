import pytest

from tests.conftest import ALICE, entry


def post(client, **overrides):
    return client.post("/entries", json=entry(**overrides), headers=ALICE)


def entries_of(client, ref="NB-001"):
    r = client.get(f"/clients/{ref}/entries", headers=ALICE)
    assert r.status_code == 200
    return r.json()["entries"]


def codes(resp):
    return [w["code"] for w in resp.json()["warnings"]]


# --- validation -------------------------------------------------------------

@pytest.mark.parametrize("amount", ["0", "0.00", "-5.00", "10.005", "1000000000.01"])
def test_invalid_amount_rejected(client, amount):
    assert post(client, amount=amount).status_code == 422


def test_amount_at_cap_accepted(client):
    assert post(client, amount="1000000000.00").status_code == 201


def test_unknown_currency_rejected(client):
    assert post(client, currency="XYZ").status_code == 422


def test_future_date_rejected(client):
    assert post(client, effective_date="2999-01-01").status_code == 422


@pytest.mark.parametrize(
    "field", ["client_ref", "type", "amount", "currency", "effective_date", "external_id"]
)
def test_missing_field_rejected(client, field):
    body = entry()
    del body[field]
    assert client.post("/entries", json=body, headers=ALICE).status_code == 422


def test_extra_field_firm_id_rejected(client):
    assert post(client, firm_id=2).status_code == 422


def test_invalid_entry_not_saved(client):
    post(client, amount="-1.00")
    assert client.get("/clients/NB-001/entries", headers=ALICE).status_code == 404


# --- idempotency ------------------------------------------------------------

def test_same_external_id_same_data_is_idempotent(client):
    first = post(client)
    second = post(client)
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["warnings"] == []
    assert second.json()["entry"]["id"] == first.json()["entry"]["id"]
    assert len(entries_of(client)) == 1


def test_same_external_id_different_data_conflicts(client):
    assert post(client).status_code == 201
    assert post(client, amount="999.00").status_code == 409
    assert len(entries_of(client)) == 1


# --- lookalike duplicates ---------------------------------------------------

def test_lookalike_saved_and_flagged(client):
    original = post(client, external_id="TX-1").json()["entry"]
    r = post(client, external_id="TX-2")
    assert r.status_code == 201
    warning = next(w for w in r.json()["warnings"] if w["code"] == "possible_duplicate")
    assert warning["entry_id"] == original["id"]
    new = r.json()["entry"]
    assert new["possible_duplicate_of"] == original["id"]
    assert len(entries_of(client)) == 2

    flags = client.get("/flags", headers=ALICE)
    assert flags.status_code == 200
    assert new["id"] in [e["id"] for e in flags.json()["entries"]]


def test_non_lookalike_not_flagged(client):
    post(client, external_id="TX-1")
    r = post(client, external_id="TX-2", amount="100.01")
    assert r.status_code == 201
    assert "possible_duplicate" not in codes(r)
    assert r.json()["entry"]["possible_duplicate_of"] is None


def test_lookalike_of_reversed_entry_not_flagged(client):
    original = post(client, external_id="TX-1").json()["entry"]
    rev = client.post(
        f"/entries/{original['id']}/reverse", json={"reason": "wrong amount"}, headers=ALICE
    )
    assert rev.status_code == 201
    r = post(client, external_id="TX-2")
    assert r.status_code == 201
    assert "possible_duplicate" not in codes(r)
    assert r.json()["entry"]["possible_duplicate_of"] is None


# --- overdraft + signs ------------------------------------------------------

def test_withdrawal_beyond_balance_saved_with_warning(client):
    post(client, amount="20.00")
    r = post(client, external_id="TX-2", type="withdrawal", amount="50.00")
    assert r.status_code == 201
    w = next(w for w in r.json()["warnings"] if w["code"] == "negative_balance")
    assert w["currency"] == "USD"
    assert w["balance"] == "-30.00"


def test_amounts_signed_by_type(client):
    post(client, external_id="D1", type="deposit", amount="100.00")
    post(client, external_id="W1", type="withdrawal", amount="30.00")
    post(client, external_id="F1", type="fee", amount="1.50")
    amounts = {e["external_id"]: e["amount"] for e in entries_of(client)}
    assert amounts == {"D1": "100.00", "W1": "-30.00", "F1": "-1.50"}


def test_entry_json_shape(client):
    e = post(client).json()["entry"]
    for key in ("id", "client_ref", "type", "amount", "currency", "effective_date",
                "external_id", "reverses_id", "reason", "possible_duplicate_of",
                "created_by", "created_at"):
        assert key in e
    assert e["created_by"] == "alice"
