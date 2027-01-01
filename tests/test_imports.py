from tests.conftest import ALICE, entry


def imp(client, rows):
    r = client.post("/imports", json={"rows": rows}, headers=ALICE)
    assert r.status_code == 200, r.text
    return r.json()


def mixed_rows():
    return [
        entry(external_id="I-1", amount="10.00"),
        entry(external_id="I-2", amount="-5.00"),           # bad: negative
        entry(external_id="I-3", amount="20.00"),
        entry(external_id="I-4", currency="XYZ"),            # bad: currency
        {k: v for k, v in entry(external_id="I-5").items() if k != "amount"},  # bad: missing
        entry(external_id="I-6", amount="30.00", effective_date="2999-01-01"),  # bad: future
    ]


def test_mixed_file_saves_good_rows_and_reports_bad(client):
    res = imp(client, mixed_rows())
    assert res["accepted"] == 2
    assert res["duplicates"] == 0
    assert res["conflicts"] == 0
    rejected = {r["row"]: r for r in res["rejected"]}
    assert set(rejected) == {1, 3, 4, 5}
    assert rejected[1]["external_id"] == "I-2"
    for r in rejected.values():
        assert isinstance(r["errors"], list) and r["errors"]
        assert all(isinstance(e, str) for e in r["errors"])

    saved = client.get("/clients/NB-001/entries", headers=ALICE).json()["entries"]
    assert sorted(e["external_id"] for e in saved) == ["I-1", "I-3"]


def test_row_with_several_problems_reports_all(client):
    res = imp(client, [entry(external_id="I-1", amount="-1.00", currency="XYZ")])
    assert res["accepted"] == 0
    assert len(res["rejected"][0]["errors"]) >= 2


def test_resent_file_adds_nothing(client):
    rows = [entry(external_id=f"R-{i}", amount=f"{i + 1}.00") for i in range(3)]
    assert imp(client, rows)["accepted"] == 3
    again = imp(client, rows)
    assert again["accepted"] == 0
    assert again["duplicates"] == 3
    saved = client.get("/clients/NB-001/entries", headers=ALICE).json()["entries"]
    assert len(saved) == 3


def test_identical_rows_different_ids_flag_second(client):
    res = imp(client, [entry(external_id="A"), entry(external_id="B")])
    assert res["accepted"] == 2
    assert len(res["possible_duplicates"]) == 1
    pd = res["possible_duplicates"][0]
    assert pd["row"] == 1
    assert pd["external_id"] == "B"
    saved = {e["external_id"]: e for e in
             client.get("/clients/NB-001/entries", headers=ALICE).json()["entries"]}
    assert pd["matches_entry_id"] == saved["A"]["id"]
    assert saved["B"]["possible_duplicate_of"] == saved["A"]["id"]


def test_conflicting_row_counted(client):
    assert client.post("/entries", json=entry(external_id="C-1"), headers=ALICE).status_code == 201
    res = imp(client, [entry(external_id="C-1", amount="555.00"),
                       entry(external_id="C-2", amount="1.00")])
    assert res["conflicts"] == 1
    assert res["accepted"] == 1
    saved = {e["external_id"]: e for e in
             client.get("/clients/NB-001/entries", headers=ALICE).json()["entries"]}
    assert saved["C-1"]["amount"] == "100.00"
