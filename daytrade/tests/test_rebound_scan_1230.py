"""2026-12-30 跌深好股有 8 檔不在收錄清單、整天沒報價：加進盤中掃描，只比對到價提醒，不影響其他訊號與請求數。"""
import json
from datetime import datetime

import pytest

from dt import live
from dt.debug import TZ
from tests.test_live import FakeClock, FakeMis, msg

PLAN = {"buyLow": 90.0, "buyHigh": 95.0, "buyWhy": "低點附近", "stop": 85.0, "chase": 97.0, "trigger": 96.0, "exits": [{"fib": 0.382, "px": 110.0, "agree": []}]}


def rb_row(code, mkt=None, **k):
    return {"code": code, "name": "測" + code, "close": 100.0, "stage": "turn", "turned": True, "plan": PLAN, **({"mkt": mkt} if mkt else {}), **k}


@pytest.mark.parametrize("n,extra,sizes", [
    (465, 7, [120, 120, 120, 112]),      # 12/30 收盤後的實際數量：仍是 4 批
    (480, 8, [122, 122, 122, 122]),      # 剛好滿批也不多開一批
    (0, 3, [3]), (0, 0, []), (120, 40, [120, 40])])
def test_extra_codes_fill_existing_batches(n, extra, sizes):
    codes, add = [f"c{i}" for i in range(n)], [f"x{i}" for i in range(extra)]
    chunks = live.scan_chunks(codes, add)
    assert [len(c) for c in chunks] == sizes
    assert sorted(sum(chunks, [])) == sorted(codes + add)
    assert [c for ch in chunks for c in ch if c[0] == "c"] == codes


def test_rb_only_stock_feeds_nothing_but_the_price_alert(monkeypatch):
    mon = live.Monitor({}, live.live_cfg({}))
    mon.rb, mon.rb_only = {"1234": rb_row("1234"), "5678": rb_row("5678")}, {"1234"}
    called = []
    for fn in ("flow", "pick", "streak", "overnight_entry", "seal_track", "ob_ratio"):
        monkeypatch.setattr(mon, fn, lambda q, ts, fn=fn: called.append((fn, q["code"])))

    class M:
        def fetch(self, chunk):
            return b"", [msg(c, "94", 10) | {"y": "100"} for c in chunk]
    out = live.scan_universe(mon, M(), [["1234", "5678"]], lambda: datetime(2026, 12, 9, 10, 0, tzinfo=TZ), live.new_scan())
    assert out == ([], [], [], []) and {c for _, c in called} == {"5678"} and len(called) == 6
    assert [k for k, _ in mon.rb_new] == ["rb_support"] * 2 and "1234" not in mon.quotes
    assert mon.rb_status() == {"要盯": 2, "有報價": 2, "只為提醒加抓": 1, "沒報價": []}


@pytest.mark.parametrize("mkt,asked", [("TPEX", {"otc_1234.tw"}), ("TWSE", {"tse_1234.tw"}), (None, {"tse_1234.tw", "otc_1234.tw"})])
def test_live_quotes_and_alerts_a_listed_stock_outside_the_scan_list(monkeypatch, tmp_path, mkt, asked):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs/data").mkdir(parents=True)
    rows = [rb_row("1234", mkt), rb_row("9999", "TWSE"), rb_row("7777", "TWSE", turned=False)]
    (tmp_path / "docs/data/market.json").write_text(json.dumps({"rebound": {"date": "2026-12-08", "rows": rows}}))
    (tmp_path / "docs/data/stocks.json").write_text(json.dumps({"stocks": [{"code": "2330", "name": "台積電", "mkt": "TWSE", "t": [500] * 5}]}))
    sent, ex = [], []
    monkeypatch.setattr(live, "dc_send", lambda text, *a, **k: sent.append((k.get("event"), text)) or True)
    monkeypatch.setattr(live, "fetch_fut_quote", lambda *a, **k: None)
    monkeypatch.setattr(live, "fetch_alerts", lambda *a, **k: [])
    clock = FakeClock(datetime(2026, 12, 9, 8, 58, tzinfo=TZ))

    class M(FakeMis):
        def fetch(self, exch):
            ex.append(list(exch))
            # 9999 交易所沒回（暫停交易）：要列在沒報價
            return b"", [msg(c, "94", 10) | {"y": "100"} for c in dict.fromkeys(e.split("_")[1][:-3] for e in exch) if c in ("1234", "2330", "AAA")]
    live.run_live({"live": {"watch": ["AAA"], "end": "09:10"}}, None, sleep=clock.sleep, now_fn=clock.now, mis=M(clock, None))
    scans = [e for e in ex if "tse_2330.tw" in e]
    assert scans and all({x for x in e if "1234" in x} == asked for e in scans) and not any("7777" in x for e in ex for x in e)
    assert [e for e, _ in sent if str(e).startswith("rb_")] == ["rb_support"]      # 一天一次
    doc = json.loads((tmp_path / "docs/debug-live.json").read_text())
    s = next(x for x in doc["steps"] if x["name"] == "summary")["infos"]["rebound_quotes"]
    assert s == {"要盯": 2, "有報價": 1, "只為提醒加抓": 2, "沒報價": ["9999 測9999"]}
    assert "1234" not in json.loads((tmp_path / live.EVENTS_PATH).read_text())["quotes"]
