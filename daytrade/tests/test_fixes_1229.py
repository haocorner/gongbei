"""2026-12-29 第二輪偵錯：掃描等逾時、DNS、通知分類、暫定快照漏股票、隔日沖漏結算。"""
import json
import socket
import threading
import time
from datetime import datetime, timedelta

import pytest

import run
from dt import live, notify_filter as nf, output, overnight, store, themes
from dt.debug import TZ


# ---------- 全市場掃描 ----------
def test_scan_asks_in_parallel_and_keeps_signals_on_one_thread():
    main, seen, used, state = threading.get_ident(), [], [], {"now": 0, "max": 0}
    lock, both = threading.Lock(), threading.Barrier(3, timeout=5)

    class M:
        PARALLEL = 3
        fetch = None

        def fetch_once(self, chunk):
            with lock:
                state["now"] += 1
                state["max"] = max(state["max"], state["now"])
            both.wait()                              # 三批要真的同時在路上，不然這裡會逾時
            with lock:
                state["now"] -= 1
            return b"", [{"c": c, "z": "101", "v": "5", "y": "100", "o": "100", "h": "101", "l": "100"} for c in chunk]
    mon, scan = live.Monitor({}, live.live_cfg({})), live.new_scan()
    mon.flow = lambda q, ts: used.append(threading.get_ident()) or seen.append(q["code"])
    clock = [datetime(2026, 12, 29, 10, 0, tzinfo=TZ)]
    sc, stop = live.Scanner(mon, M(), [["A"], ["B"], ["C"]], lambda: clock[0], scan), time.monotonic() + 5
    while len(seen) < 3 and time.monotonic() < stop:
        sc.pump()
        clock[0] += timedelta(seconds=30 if len(sc.busy) < 3 and not seen else 0)
        time.sleep(0.01)
    sc.close()
    assert state["max"] == 3 and sorted(seen) == ["A", "B", "C"] and set(used) == {main}


def test_parallel_requests_keep_the_same_pace_and_own_connection():
    starts, ops, lock = [], set(), threading.Lock()
    m = live.Mis()
    m.ready, m.GAP = True, 0.1

    class Op:
        def open(self, req, timeout=None):
            with lock:
                starts.append(time.monotonic())
                assert self not in ops, "同一條連線不能同時用"
                ops.add(self)
            time.sleep(0.35)                         # 回應比間隔久：以前要等它回來才問下一批
            with lock:
                ops.discard(self)
            raise TimeoutError("timed out")
    while not m.idle.empty():
        m.idle.get()
    for op in (Op(), Op(), Op()):
        m.idle.put(op)
    ts = [threading.Thread(target=lambda: pytest.raises(TimeoutError, m.fetch_once, ["tse_1.tw"])) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert min(gaps) >= 0.09 and starts[-1] - starts[0] < 0.35     # 沒有問得更密，但不用排隊等逾時
    assert m.sent == 3 and m.retry_kinds == {"timeout": 3} and m.idle.qsize() == 3


def test_cookie_page_opened_once_for_all_connections():
    m, n = live.Mis(sleep=lambda s: None), []
    m._warm = lambda op=None: n.append(op)
    m._get = lambda url, timeout=None, op=None: b'{"msgArray":[{"c":"1"}]}'
    [m.fetch_once(["a"]) for _ in range(3)]
    assert len(n) == 1


def test_dns_failure_uses_last_known_address(monkeypatch):
    calls = []

    class Sock:
        def getpeername(self): return ("1.2.3.4", 443)

    def connect(addr, timeout=None, source=None):
        calls.append(addr[0])
        if addr[0] == "mis.test" and len(calls) > 1:
            raise socket.gaierror(-5, "No address associated with hostname")
        return Sock()
    monkeypatch.setattr(live.socket, "create_connection", connect)
    monkeypatch.setattr(live, "_IPS", {})
    live.dial(("mis.test", 443), 1)
    live.dial(("mis.test", 443), 1)
    assert calls == ["mis.test", "mis.test", "1.2.3.4"]
    with pytest.raises(socket.gaierror):
        monkeypatch.setattr(live.socket, "create_connection", lambda *a: (_ for _ in ()).throw(socket.gaierror(-5, "x")))
        live.dial(("other.test", 443), 1)            # 從沒連上過：照樣報錯


# ---------- 通知分類 ----------
@pytest.mark.parametrize("text,event", [
    ("📐 4510 高鋒 反彈到均價線 42.96 過不去、再轉弱，現價 42.55（+0.9%）", "sig"),              # 12/29 被推到📈反彈訊號
    ("🎯 4510 高鋒 午盤大盤開高走低，弱勢股反彈到 42 後再轉弱", "sig"),
    ("📐 5434 崇越 回測均價線 411.28 不破、再轉強（開盤不在濾網區間，今天不做，僅參考）", "sig"),  # 12/29 當成候選進場推出去
    ("📉 6945 甲 漲跌幅 -9.1% 現價 1", None),                                                   # 跌 9% 一直沒推，漲 9% 有推
    ("📈 2383 乙 漲跌幅 +9.1% 現價 1", None),
    ("✅ 1 做空到達目標 現價 3：先出一半，其餘移動停利（彈破 3 出場）", "candidate_target"),
    ("⏸️ 1 做多進場價到了 現價 2，但接近漲停（不追），條件不符不進", "candidate_entry"),
    ("🎯 1 做多進場確認 現價 2", "candidate_entry"),
    ("📈 盤中反彈訊號（初步反彈・做多觀察）", "rebound"),
])
def test_classify_text(text, event):
    assert nf.classify_text(text) == event
    assert nf.allow(nf.DEFAULT, event) == (event != "sig")


@pytest.mark.parametrize("text,cat", [
    ("📡 即時監控啟動：4 檔。通知：60秒大額成交與委買賣大單", "report"),
    ("📴 即時監控結束：輪詢 392 次（大額成交 5、委買賣大單 1）", "report"),
    ("📊 今日大單打入訊號結果", "report"),
    ("💥 大單打入（盤中選股提示）", "big"),
    ("📈 盤中反彈訊號（初步反彈）", "rebound"),
])
def test_system_messages_go_to_report_channel(text, cat):
    assert output.dc_category(text=text) == cat


# ---------- 13:40 暫定快照 ----------
def test_afternoon_keeps_stocks_without_a_trade_this_second(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    codes = [f"{1000 + i}" for i in range(1200)]
    old = {c: {"code": c, "name": c, "market": "TWSE", "close": 9, "volume": 1000} for c in codes}
    store.save({"date": "2026-12-28", "quotes": old, "inst": {}, "meta": {}}, 30)

    class Mis:
        def fetch(self, exch):
            out = []
            for e in exch:
                c = e[4:8]
                k = int(c) % 4
                m = {"c": c, "n": c, "ex": "tse", "d": "20261229", "z": "-", "pz": "-", "y": "9", "o": "9", "h": "11", "l": "9", "v": "5"}
                if e == "tse_t00.tw":
                    return b"", []
                m.update({0: {"z": "10"}, 1: {"pz": "10"}, 2: {"trade": {"z": "10", "t": "10:00:00"}}, 3: {"o": "-", "h": "-", "l": "-", "v": "0"}}[k])
                out.append(m)
            return b"", out
    monkeypatch.setattr(run.live, "Mis", Mis)
    monkeypatch.setattr(run.S, "get_trading_date", lambda *a: "2026-12-29")
    monkeypatch.setattr(run, "datetime", type("D", (datetime,), {"now": classmethod(lambda c, tz=None: datetime(2026, 12, 29, 13, 40, tzinfo=tz))}))   # 固定在那天，不然隔天起會改用今天
    monkeypatch.setattr(run, "cmd_screen", lambda *a: 0)
    monkeypatch.setattr(run, "notify_overnight", lambda *a: None)
    monkeypatch.setattr(run, "finish", lambda r, *a, **k: 0)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    run.cmd_afternoon({}, None)
    q = store.load("2026-12-29")["quotes"]
    assert len(q) == 900 and {x["close"] for x in q.values()} == {10.0}   # 今天有成交的都在；整天沒成交的不補


def test_overnight_row_missing_from_provisional_snapshot_is_settled_later(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(overnight, "scan", lambda *a, **k: {"date": "2026-12-29", "rows": []})
    overnight.os.makedirs(overnight.DIR)
    path = overnight.os.path.join(overnight.DIR, "2026-12-28.json")
    json.dump({"date": "2026-12-28", "rows": [{"c": c, "side": "long", "k": "lu", "close": 100} for c in ("6902", "1111")]}, open(path, "w"))
    day = lambda **q: {"date": "2026-12-29", "quotes": {k[1:]: {"open": v, "close": v} for k, v in q.items()}}
    before = {"date": "2026-12-28", "quotes": {}}
    overnight.record([before, day(c1111=101)])                      # 暫定快照缺 6902
    assert ["ro" in r for r in json.load(open(path))["rows"]] == [False, True]
    overnight.record([before, day(c1111=101, c6902=102)])
    rows = json.load(open(path))["rows"]
    assert rows[0]["ro"] == round(2 - overnight.COST, 2) and rows[1]["ro"] == round(1 - overnight.COST, 2)
    overnight.record([before, day(c1111=150, c6902=150)])           # 都結算過就不再動
    assert json.load(open(path))["rows"] == rows


# ---------- 整理過的共用程式 ----------
def test_expand_alert():
    stock = {"h": [10] * 6, "l": [9] * 6, "c": [9.5] * 6}
    one = {"id": "a", "code": "1", "price": 5.0, "dir": "up"}
    assert live.expand_alert(one, {}, {}) == [one]
    lv = {"id": "1-levels", "code": "1", "kind": "levels", "name": "甲"}
    assert live.expand_alert(lv, {}, {}) == []                      # 沒有歷史資料：不監控
    out = live.expand_alert(lv, {"1": stock}, {})
    assert len(out) == 9 and all(x["parent"] == "1-levels" and x["code"] == "1" and x["price"] > 0 for x in out)


def test_best_price_ignores_missing_and_market_orders():
    assert live.best({}) == {"bb": None, "ba": None}
    assert live.best({"book": {"bid": [(None, 3), (9, 1)], "ask": [(10, 1)]}}) == {"bb": None, "ba": 10}


def test_flow_row_needs_no_previous_close():
    win = [{"quotes": {"1": {"close": 10, "value": 1e8}}}] * 6
    r = themes.flow_row("甲", ["1"], [1.0] * 6, win)
    assert r["chg1"] is None and r["chg5"] == 0 and r["top"] == [["1", "1", None, 1.0]]


def test_2027_holidays():
    skip = json.load(open(run.os.path.join(run.os.path.dirname(run.__file__), "config.json"), encoding="utf-8"))["skip_dates"]
    y = [d for d in skip if d[:4] == "2027"]
    assert len(y) == len(set(y)) == 19 and all(datetime.fromisoformat(d).weekday() < 5 for d in y)
    assert run.next_trading_day("2027-02-01", {"skip_dates": skip}) == "2027-02-11"      # 證交所：2/1 封關、2/11 開紅盤
