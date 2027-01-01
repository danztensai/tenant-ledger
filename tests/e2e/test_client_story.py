"""End-to-end client story (§11b): real uvicorn server, real HTTP.

Set E2E_BASE_URL to run against an already-running server (e.g. the Docker container).
"""
import os
import socket
import subprocess
import sys
import time
import uuid
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
ALICE = {"X-API-Key": "alice-write"}
SAM = {"X-API-Key": "sam-support"}
CAROL = {"X-API-Key": "carol-write"}


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    env_url = os.environ.get("E2E_BASE_URL")
    if env_url:
        yield env_url.rstrip("/")
        return
    port = _free_port()
    db_path = tmp_path_factory.mktemp("e2e") / "e2e.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{db_path}"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=REPO_ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 15
        while True:
            if proc.poll() is not None:
                out = proc.stdout.read().decode(errors="replace")
                pytest.fail(f"uvicorn exited early ({proc.returncode}):\n{out}")
            try:
                if httpx.get(f"{url}/health", timeout=1).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                pytest.fail("server did not become healthy within 15s")
            time.sleep(0.1)
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


@pytest.fixture(scope="module")
def http(base_url):
    with httpx.Client(base_url=base_url, timeout=10) as c:
        yield c


def D(s):
    return Decimal(s)


def test_client_story(http):
    run = uuid.uuid4().hex[:8]
    ref = f"E2E-{run}"

    def row(n, type_, amount, date, currency="USD"):
        return {"client_ref": ref, "type": type_, "amount": amount, "currency": currency,
                "effective_date": date, "external_id": f"{run}-{n}"}

    good = [
        row("g1", "deposit", "1000.00", "2026-03-10"),
        row("g2", "withdrawal", "200.00", "2026-03-20"),
        row("g3", "fee", "5.00", "2026-03-31"),
        row("g4", "deposit", "500.00", "2026-04-05"),
        row("g5", "withdrawal", "50.00", "2026-04-15"),
    ]
    bad = [
        row("b1", "deposit", "-10.00", "2026-04-01"),              # negative amount
        row("b2", "deposit", "10.00", "2026-04-01", currency="XYZ"),  # unknown currency
        row("b3", "deposit", "10.00", "2099-01-01"),              # future date
    ]
    file_rows = good + bad

    # (1) alice imports 5 good + 3 bad rows -> 5 accepted, 3 rejected with reasons
    r = http.post("/imports", json={"rows": file_rows}, headers=ALICE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["accepted"] == 5
    assert sorted(x["row"] for x in body["rejected"]) == [5, 6, 7]
    assert all(x["errors"] for x in body["rejected"])
    bal = http.get(f"/clients/{ref}/balance", headers=ALICE).json()
    balance_after_import = bal["balances"]["USD"]
    assert D(balance_after_import) == D("1245.00")

    # (2) same file re-sent -> nothing new, 5 duplicates
    r = http.post("/imports", json={"rows": file_rows}, headers=ALICE)
    assert r.status_code == 200, r.text
    assert r.json()["accepted"] == 0
    assert r.json()["duplicates"] == 5

    # (3) staff re-enter the 2026-04-05 custodian deposit with a new external_id -> saved + flagged
    entries = http.get(f"/clients/{ref}/entries", headers=ALICE).json()["entries"]
    original = next(e for e in entries if e["external_id"] == f"{run}-g4")
    r = http.post("/entries", json={**good[3], "external_id": f"{run}-manual"}, headers=ALICE)
    assert r.status_code == 201, r.text
    dup = r.json()["entry"]
    warnings = r.json()["warnings"]
    assert any(w["code"] == "possible_duplicate" and w["entry_id"] == original["id"] for w in warnings)
    assert dup["possible_duplicate_of"] == original["id"]
    flagged_ids = [e["id"] for e in http.get("/flags", headers=ALICE).json()["entries"]]
    assert dup["id"] in flagged_ids

    # (4) alice reverses it with reason "duplicate" -> balance back to post-import value
    r = http.post(f"/entries/{dup['id']}/reverse", json={"reason": "duplicate"}, headers=ALICE)
    assert r.status_code == 201, r.text
    assert r.json()["entry"]["reverses_id"] == dup["id"]
    bal = http.get(f"/clients/{ref}/balance", headers=ALICE).json()
    assert D(bal["balances"]["USD"]) == D(balance_after_import)

    # (5) quarter-end balance as_of 2026-03-31 excludes April entries
    r = http.get(f"/clients/{ref}/balance", params={"as_of": "2026-03-31"}, headers=ALICE)
    assert r.status_code == 200, r.text
    q1_close = D(r.json()["balances"]["USD"])
    assert q1_close == D("795.00")  # 1000 - 200 - 5

    # (6) monthly summary for April adds up
    r = http.get(f"/clients/{ref}/summary", params={"month": "2026-04"}, headers=ALICE)
    assert r.status_code == 200, r.text
    usd = {k: D(v) for k, v in r.json()["currencies"]["USD"].items()}
    assert usd["opening"] == q1_close
    assert usd["net_change"] == usd["inflows"] - usd["outflows"] - usd["fees"]
    assert usd["closing"] == usd["opening"] + usd["net_change"]

    # (7) sam (support) overview -> exactly 5 fields; full history -> 403
    r = http.get(f"/clients/{ref}/overview", headers=SAM)
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"client_ref", "balances", "last_activity_date", "entry_count", "under_review"}
    assert http.get(f"/clients/{ref}/entries", headers=SAM).status_code == 403

    # (8) other firm (carol) reads this Northbridge client -> 404
    assert http.get(f"/clients/{ref}/balance", headers=CAROL).status_code == 404

    # (9) audit (newest first) shows alice's import, the reversal, and sam's lookup, in that order
    r = http.get("/audit", params={"limit": 200}, headers=ALICE)
    assert r.status_code == 200, r.text
    events = r.json()["events"]

    def first_index(pred):
        for i, ev in enumerate(events):
            if pred(ev):
                return i
        pytest.fail(f"audit event not found; got {[(e['actor'], e['action']) for e in events[:20]]}")

    i_view = first_index(lambda e: e["actor"] == "sam" and e["action"] == "view_overview")
    i_rev = first_index(lambda e: e["actor"] == "alice" and "revers" in e["action"])
    i_imp = first_index(lambda e: e["actor"] == "alice" and "import" in e["action"])
    assert i_view < i_rev < i_imp  # newest first: sam's view, then reversal, then import
