from datetime import datetime, timezone

from tests.conftest import ALICE, entry


def create(client, **kw):
    r = client.post("/entries", json=entry(**kw), headers=ALICE)
    assert r.status_code == 201, r.text
    return r.json()["entry"]


def balance(client, as_of=None, ref="NB-001"):
    url = f"/clients/{ref}/balance" + (f"?as_of={as_of}" if as_of else "")
    return client.get(url, headers=ALICE)


def summary(client, month, ref="NB-001"):
    r = client.get(f"/clients/{ref}/summary?month={month}", headers=ALICE)
    assert r.status_code == 200, r.text
    return r.json()


def test_balance_as_of_excludes_later_entries(client):
    create(client, external_id="Q1", amount="100.00", effective_date="2026-03-31")
    create(client, external_id="Q2", amount="40.00", effective_date="2026-04-01")
    r = balance(client, "2026-03-31")
    assert r.status_code == 200
    body = r.json()
    assert body["client_ref"] == "NB-001"
    assert body["as_of"] == "2026-03-31"
    assert body["balances"] == {"USD": "100.00"}
    assert balance(client).json()["balances"] == {"USD": "140.00"}


def test_balances_separated_by_currency(client):
    create(client, external_id="U", amount="100.00", currency="USD")
    create(client, external_id="E", amount="50.00", currency="EUR")
    create(client, external_id="E2", type="fee", amount="2.50", currency="EUR")
    assert balance(client).json()["balances"] == {"USD": "100.00", "EUR": "47.50"}


def test_balance_unknown_client_404(client):
    assert balance(client, ref="NOPE-1").status_code == 404


def test_summary_unknown_client_404(client):
    r = client.get("/clients/NOPE-1/summary?month=2026-03", headers=ALICE)
    assert r.status_code == 404


def test_monthly_summary_adds_up(client):
    create(client, external_id="S0", amount="1000.00", effective_date="2026-02-10")  # before month
    create(client, external_id="S1", amount="500.00", effective_date="2026-03-05")   # inflow
    create(client, external_id="S2", type="withdrawal", amount="200.00",
           effective_date="2026-03-10")                                              # outflow
    create(client, external_id="S3", type="fee", amount="10.00",
           effective_date="2026-03-15")                                              # fee
    create(client, external_id="S4", amount="1.00", effective_date="2026-04-01")     # after month

    usd = summary(client, "2026-03")["currencies"]["USD"]
    # opening = 1000 ; net = +500 -200 -10 = 290 ; closing = 1290
    assert usd == {
        "opening": "1000.00",
        "inflows": "500.00",
        "outflows": "200.00",   # reported positive
        "fees": "10.00",        # reported positive
        "reversals": "0.00",    # corrections posted this month (signed)
        "net_change": "290.00",
        "closing": "1290.00",
    }


def test_summary_with_reversal(client):
    # Reversals are dated UTC today, so the reversal lands in the current month,
    # while the original month's summary stays unchanged (history is stable).
    today = datetime.now(timezone.utc).date()
    this_month = today.strftime("%Y-%m")

    create(client, external_id="B", amount="1000.00", effective_date="2026-01-05")
    wrong = create(client, external_id="W", type="withdrawal", amount="300.00",
                   effective_date="2026-01-10")
    before = summary(client, "2026-01")["currencies"]["USD"]
    assert before["closing"] == "700.00"

    r = client.post(f"/entries/{wrong['id']}/reverse", json={"reason": "wrong client"},
                    headers=ALICE)
    assert r.status_code == 201
    assert r.json()["entry"]["effective_date"] == today.isoformat()

    # original month unchanged
    assert summary(client, "2026-01")["currencies"]["USD"] == before
    # current month: opening 700, reversal puts 300 back -> net +300, closing 1000
    # The reversal has its own signed line; no bucket goes negative.
    cur = summary(client, this_month)["currencies"]["USD"]
    assert cur["reversals"] == "300.00"
    assert (cur["inflows"], cur["outflows"], cur["fees"]) == ("0.00", "0.00", "0.00")
    assert cur["opening"] == "700.00"
    assert cur["net_change"] == "300.00"
    assert cur["closing"] == "1000.00"
    assert balance(client).json()["balances"] == {"USD": "1000.00"}


def test_summary_separates_currencies(client):
    create(client, external_id="U", amount="10.00", currency="USD", effective_date="2026-05-02")
    create(client, external_id="G", amount="20.00", currency="GBP", effective_date="2026-05-03")
    cur = summary(client, "2026-05")["currencies"]
    assert cur["USD"]["closing"] == "10.00"
    assert cur["GBP"]["closing"] == "20.00"
