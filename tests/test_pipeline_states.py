"""State ingestion (LegiScanStates): all-state search, bulk datasets on the first load, nightly
getBill for new candidates, out-of-scope hits (other states, the U.S. Congress), query counts.

The LegiScan responses are synthetic (a small dataset ZIP built here), served through the same
replay session the recorded fixtures use: no live calls.
"""

from __future__ import annotations

import base64
import io
import json
import zipfile

import pytest

from navigator.pipeline import ingest
from navigator.pipeline.replay import ReplaySession, fixture_key
from navigator.pipeline.sources import legiscan as L
from navigator.pipeline.sources.base import validate_record
from navigator.pipeline.state import State
from navigator.sources.http import HttpClient

URL = L.BASE_URL
Q = '"artificial intelligence"'
HTML = ("<html><body><p>Assembly Bill No. 7. Legislative Counsel's Digest: this bill would regulate tools.</p>"
        "<p>SECTION 1. A deployer of an automated decision system shall disclose its use.</p>"
        "<p>SEC. 2. This act takes effect on January 1, 2027.</p></body></html>")


def bill(bid, state, number, docs=((70, "2026-02-01", "Introduced"),), change="h1", special=0):
    return {"bill_id": bid, "change_hash": change, "state": state, "bill_number": number, "body": "A",
            "title": f"{number} title", "description": "", "session": {"session_id": 2172, "year_start": 2025,
                                                                         "year_end": 2026, "special": special},
            "history": [{"date": "2026-02-01", "action": "Introduced"}], "sponsors": [{"name": "Jane Doe"}],
            "referrals": [], "url": f"https://legiscan.com/{state}/bill/{number}/2025", "state_link": f"https://leg.example/{number}",
            "texts": [{"doc_id": d, "date": dt, "type": ty, "mime": "text/html", "state_link": f"https://leg.example/t/{d}"}
                      for d, dt, ty in docs]}


def dataset_zip(bills: list[dict]) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for b in bills:
            z.writestr(f"CA/2025-2026_Regular_Session/bill/{b['bill_number']}.json", json.dumps({"bill": b}))
        z.writestr("CA/2025-2026_Regular_Session/people/1.json", "{}")
    return base64.b64encode(buf.getvalue()).decode()


def responses(search: dict[int, str], extra: dict | None = None) -> dict:
    def ok(key, body):
        return {key: {"status": 200, "content_type": "application/json", "body": json.dumps({"status": "OK", **body})}}
    r = {}
    r.update(ok(fixture_key("GET", URL, {"op": "getSearchRaw", "state": "ALL", "query": Q, "year": 2, "page": 1}),
                {"searchresult": {"summary": {"page_current": 1, "page_total": 1, "count": len(search)},
                                  "results": [{"bill_id": b, "change_hash": h, "relevance": 50} for b, h in search.items()]}}))
    r.update(ok(fixture_key("GET", URL, {"op": "getDatasetList"}), {"datasetlist": [
        {"state_id": 5, "session_id": 2172, "access_key": "k1", "prior": 0},     # CA, current
        {"state_id": 5, "session_id": 1900, "access_key": "k0", "prior": 1},     # CA, a prior session: skipped
        {"state_id": 43, "session_id": 2200, "access_key": "k2", "prior": 0}]}))  # TX: not configured, never downloaded
    r.update(ok(fixture_key("GET", URL, {"op": "getDataset", "id": 2172, "access_key": "k1"}),
                {"dataset": {"zip": dataset_zip([bill(1, "CA", "AB7"), bill(2, "CA", "AB8")])}}))
    for doc in (70, 71):
        r.update(ok(fixture_key("GET", URL, {"op": "getBillText", "id": doc}),
                    {"text": {"doc_id": doc, "mime": "text/html", "doc": base64.b64encode(HTML.encode()).decode()}}))
    r.update(extra or {})
    return r


def source(st, recorded, bulk=None):
    session = ReplaySession(recorded)
    client = L.LegiScanClient("TESTKEY", st, HttpClient(delay=0, max_retries=0, session=session), budget=100)
    return L.LegiScanStates(client, ["CA"], queries=[Q], bulk=bulk), session


@pytest.fixture()
def st(tmp_path):
    with State(tmp_path / "state.db") as s:
        yield s


def test_first_load_uses_datasets_and_skips_other_states(st):
    src, session = source(st, responses({1: "h1", 3: "x", 99: "y"}))  # 3: a TX bill; 99: a U.S. Congress bill
    c = ingest.collect(src, st, since=None)
    assert [f.record["id"] for f in c.changed] == ["us-ca/2025-2026/ab/7"] and c.out_of_scope == 2 and not c.failures
    rec = c.changed[0].record
    assert validate_record(rec) == [] and rec["jurisdiction"] == "US-CA"
    assert rec["source"]["credit"].startswith("Data from LegiScan") and rec["urls"]["official"].startswith("https://leginfo.")
    ops = [k.split("op=")[1].split("&")[0] for k in session.calls]
    assert ops == ["getSearchRaw", "getDatasetList", "getDataset", "getBillText"]  # no getBill: the dataset had it
    assert st.queries("legiscan") == 4 and st.key_for("legiscan", 1) == "us-ca/2025-2026/ab/7"


def test_next_night_skips_known_bills_and_fetches_only_changes(st):
    first, _ = source(st, responses({1: "h1", 99: "y"}))
    c = ingest.collect(first, st, since=None)
    for f in c.changed:
        ingest.mark_seen(st, "legiscan", f)
    before = st.queries("legiscan")
    new = bill(4, "CA", "SB4", docs=((71, "2026-10-30", "Introduced"),))
    extra = {fixture_key("GET", URL, {"op": "getBill", "id": 4}):
             {"status": 200, "content_type": "application/json", "body": json.dumps({"status": "OK", "bill": new})}}
    nightly, session = source(st, responses({1: "h1", 99: "y", 4: "h4"}, extra))
    c2 = ingest.collect(nightly, st, since="2026-10-31T00:00:00Z")
    assert c2.skipped == 2 and [f.record["id"] for f in c2.changed] == ["us-ca/2025-2026/sb/4"]
    ops = [k.split("op=")[1].split("&")[0] for k in session.calls]
    assert ops == ["getSearchRaw", "getBill", "getBillText"]  # no datasets on a nightly run
    assert st.queries("legiscan") == before + 3


def test_bill_numbers_of_every_shape():
    assert L._number("AB1018") == ("ab", 1018) and L._number("HB 1") == ("hb", 1)
    assert L._number("PR26-0078") == ("pr26", 78) and L._number("B26-0001") == ("b26", 1)
    assert L._number("A01234") == ("a", 1234) and L._number("S.B. 5") == ("sb", 5)


def test_special_sessions_get_their_own_session_label():
    assert L.bill_key_for(bill(5, "TX", "HB1", special=1)) == "us-tx/2025-2026-special-2172/hb/1"
    assert L.STATE_CODES[5] == "CA" and L.STATE_CODES[51] == "DC" and len(L.ALL_STATES) == 51


def test_state_preambles_are_not_classified(tmp_path):
    from navigator.pipeline.process import Processor
    from navigator.pipeline.store import RecordStore
    with State(tmp_path / "s.db") as st:
        src, _ = source(st, responses({1: "h1"}))
        rec = ingest.collect(src, st, since=None).changed[0].record
        out, res = Processor(st, RecordStore(tmp_path / "r")).process(rec)
    assert [s["label"] for s in out["sections"]] == ["Sec. 1"]  # the Preamble (title, digest) mentions AI too


def test_priority_states_drain_first():
    from navigator.pipeline.worker import priority_key
    rows = [{"bill_key": k, "unit_id": k + "/s"} for k in
            ("us-wy/2026/hb/1", "us-fed/119/hr/2", "us-ny/2025-2026/s/3", "us-ca/2025-2026/ab/4")]
    assert [r["bill_key"][:5] for r in sorted(rows, key=priority_key(["CA", "NY"]))] == ["us-ca", "us-ny", "us-fe", "us-wy"]
