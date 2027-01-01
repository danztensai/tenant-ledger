import pytest

from tests.conftest import ALICE, BOB, SAM, entry

OVERVIEW_KEYS = {"client_ref", "balances", "last_activity_date", "entry_count", "under_review"}


@pytest.fixture
def seeded(client):
    r = client.post("/entries", json=entry(external_id="S-1", amount="100.00",
                                           effective_date="2026-06-15"), headers=ALICE)
    assert r.status_code == 201
    return r.json()["entry"]


def test_support_overview_exact_keys(client, seeded):
    r = client.get("/clients/NB-001/overview", headers=SAM)
    assert r.status_code == 200
    body = r.json()
    assert set(body) == OVERVIEW_KEYS
    assert body["client_ref"] == "NB-001"
    assert body["balances"] == {"USD": "100.00"}
    assert body["last_activity_date"] == "2026-06-15"
    assert body["entry_count"] == 1
    assert body["under_review"] is False


def test_overview_under_review_when_flagged(client, seeded):
    client.post("/entries", json=entry(external_id="S-2", amount="100.00",
                                       effective_date="2026-06-15"), headers=ALICE)
    assert client.get("/clients/NB-001/overview", headers=SAM).json()["under_review"] is True


def test_support_overview_unknown_client_404(client):
    assert client.get("/clients/NOPE-1/overview", headers=SAM).status_code == 404


@pytest.mark.parametrize("method,url", [
    ("GET", "/clients/NB-001/entries"),
    ("GET", "/clients/NB-001/balance"),
    ("GET", "/clients/NB-001/balance?as_of=2026-06-30"),
    ("GET", "/clients/NB-001/summary?month=2026-06"),
    ("GET", "/flags"),
    ("GET", "/audit"),
])
def test_support_forbidden_reads(client, seeded, method, url):
    assert client.request(method, url, headers=SAM).status_code == 403


def test_support_forbidden_writes(client, seeded):
    assert client.post("/entries", json=entry(external_id="S-9"), headers=SAM).status_code == 403
    assert client.post("/imports", json={"rows": [entry(external_id="S-9")]},
                       headers=SAM).status_code == 403
    assert client.post(f"/entries/{seeded['id']}/reverse", json={"reason": "x"},
                       headers=SAM).status_code == 403


def test_read_role_cannot_write(client, seeded):
    assert client.post("/entries", json=entry(external_id="B-1"), headers=BOB).status_code == 403
    assert client.post("/imports", json={"rows": [entry(external_id="B-1")]},
                       headers=BOB).status_code == 403
    assert client.post(f"/entries/{seeded['id']}/reverse", json={"reason": "x"},
                       headers=BOB).status_code == 403


def test_read_role_can_read(client, seeded):
    assert client.get("/clients/NB-001/entries", headers=BOB).status_code == 200
    assert client.get("/clients/NB-001/overview", headers=BOB).status_code == 200


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "not-a-real-key"}])
def test_missing_or_bad_key_401(client, headers):
    assert client.get("/clients/NB-001/entries", headers=headers).status_code == 401
    assert client.post("/entries", json=entry(), headers=headers).status_code == 401


def test_support_lookup_is_audited(client, seeded):
    assert client.get("/clients/NB-001/overview", headers=SAM).status_code == 200
    events = client.get("/audit", headers=ALICE).json()["events"]
    latest = events[0]
    assert latest["actor"] == "sam"
    assert latest["action"] == "view_overview"
