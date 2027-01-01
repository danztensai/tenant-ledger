"""Tenant isolation (§7b): firm B (Eastgate/carol) must never see or touch firm A (Northbridge) data."""
import pytest

from tests.conftest import ALICE, CAROL, entry


@pytest.fixture
def nb_entry(client):
    r = client.post("/entries", json=entry(), headers=ALICE)
    assert r.status_code == 201, r.text
    return r.json()["entry"]


# Every endpoint touching Northbridge client NB-001 / its entry. New endpoints get added here.
CROSS_FIRM_CALLS = [
    ("GET", "/clients/NB-001/entries", None),
    ("GET", "/clients/NB-001/balance", None),
    ("GET", "/clients/NB-001/summary?month=2026-06", None),
    ("GET", "/clients/NB-001/overview", None),
    ("POST", "/entries/{id}/reverse", {"reason": "steal"}),
]


@pytest.mark.parametrize("method,path,body", CROSS_FIRM_CALLS, ids=[c[1] for c in CROSS_FIRM_CALLS])
def test_other_firm_gets_404(client, nb_entry, method, path, body):
    url = path.format(id=nb_entry["id"])
    r = client.request(method, url, json=body, headers=CAROL)
    assert r.status_code == 404, f"{method} {url} -> {r.status_code} {r.text}"
    assert "NB-001" not in r.text


def test_other_firm_flags_and_audit_exclude_northbridge(client, nb_entry):
    # create a flagged Northbridge lookalike so /flags has something to leak
    r = client.post("/entries", json=entry(external_id="TX-LOOKALIKE"), headers=ALICE)
    assert r.status_code == 201, r.text
    assert any(w["code"] == "possible_duplicate" for w in r.json()["warnings"])
    assert client.get("/flags", headers=ALICE).json()["entries"]  # sanity: alice sees it

    flags = client.get("/flags", headers=CAROL)
    assert flags.status_code == 200
    assert flags.json()["entries"] == []
    assert "NB-001" not in flags.text

    audit = client.get("/audit", headers=CAROL)
    assert audit.status_code == 200
    for ev in audit.json()["events"]:
        assert ev["actor"] not in ("alice", "bob", "sam")
    assert "NB-001" not in audit.text
    assert "alice" not in audit.text


def test_external_id_unique_per_firm_not_global(client, nb_entry):
    r = client.post("/entries", json=entry(external_id="TX-1"), headers=CAROL)
    assert r.status_code == 201, r.text  # no cross-firm 409 leak
    assert r.json()["entry"]["id"] != nb_entry["id"]
    # alice's data untouched
    bal = client.get("/clients/NB-001/balance", headers=ALICE).json()
    assert bal["balances"] == {"USD": "100.00"}


def test_body_with_firm_id_rejected(client):
    r = client.post("/entries", json=entry(firm_id=2), headers=ALICE)
    assert r.status_code == 422
