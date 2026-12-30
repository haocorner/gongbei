"""2026-12-28 盤中掃描太慢：請求太密、太零碎，後段股票幾乎沒更新。"""
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dt import live
from dt.debug import TZ


class Clock:
    def __init__(self): self.t = datetime(2026, 12, 28, 10, 0, tzinfo=TZ)
    def now(self): return self.t
    def tick(self, s): self.t += timedelta(seconds=s)


def row(code):
    return {"c": code, "z": "101", "v": "5", "y": "100", "o": "100", "h": "101", "l": "100", "b": "", "a": ""}


class Later:
    """假的執行緒池：每次提問花幾秒由 cost 決定，時間到了才算完成；結果由 plan(批名, 第幾次問) 決定。"""
    def __init__(self, clock, plan, cost):
        self.clock, self.plan, self.cost, self.asked, self.n = clock, plan, cost, [], {}

    def submit(self, fn, chunk):
        c, pool = chunk[0], self
        self.asked.append((c, self.clock.t))
        self.n[c] = self.n.get(c, 0) + 1
        ex, at = self.plan(c, self.n[c]), self.clock.t + timedelta(seconds=self.cost(c, self.n[c]) if callable(self.cost) else self.cost)

        class F:
            def done(self): return pool.clock.t >= at
            def result(self):
                if ex:
                    raise ex
                return at.timestamp(), [row(x) for x in chunk]
        return F()


def scan_with(plan, chunks, cost=0.5, secs=120, width=3):
    """跑 secs 秒的背景掃描，回傳（每次提問、scan、mon、scanner）。"""
    clock = Clock()
    mon, scan = live.Monitor({}, live.live_cfg({})), live.new_scan()

    class M:
        PARALLEL = width
        def fetch(self, chunk): raise AssertionError("不該直接呼叫")
    pool = Later(clock, plan, cost)
    sc = live.Scanner(mon, M(), chunks, clock.now, scan, 55, pool)
    for _ in range(int(secs / live.TICK)):
        sc.pump()
        clock.tick(live.TICK)
    return pool.asked, scan, mon, sc


ABCD = [["A"], ["B"], ["C"], ["D"]]


def test_every_batch_refreshes_within_a_minute_and_batches_are_staggered():
    asked, scan, mon, _ = scan_with(lambda c, n: None, ABCD, secs=600)
    assert set(mon.quotes) == set("ABCD") and scan["asked"] == scan["ok"]
    out = live.scan_summary(scan)
    assert out["每檔更新最長秒"] <= 60 and out["單次成功率%"] == 100
    ts = [t for _, t in asked]
    assert min((b - a).total_seconds() for a, b in zip(ts, ts[1:])) >= 10      # 四批平均錯開，不擠在一起


def test_slow_batch_does_not_block_others_and_failed_one_is_asked_again_soon():
    # A 前兩次都等滿 10 秒才逾時：其他批照常更新，A 不必等下一輪
    asked, scan, mon, _ = scan_with(lambda c, n: TimeoutError() if c == "A" and n < 3 else None, ABCD,
                                    cost=lambda c, n: 10 if c == "A" and n < 3 else 0.5, secs=50)
    t0 = asked[0][1]
    a = [(t - t0).total_seconds() for c, t in asked if c == "A"]
    assert len(a) == 3 and a[2] <= 35 and set(mon.quotes) == set("ABCD")
    assert scan["asked"] == 6 and scan["ok"] == 4


def test_repeated_failure_slows_down():
    asked, _, _, _ = scan_with(lambda c, n: TimeoutError(), ABCD, secs=600)
    ts = [t for _, t in asked]
    gaps = [(b - a).total_seconds() for a, b in zip(ts, ts[1:])]
    assert min(gaps) >= live.Scanner.SPACING and min(gaps[30:]) >= 4 * live.Scanner.SPACING   # 一直失敗就放慢，不硬敲


@pytest.mark.parametrize("code", [403, 429])
def test_refusal_pauses_and_doubles(code):
    ex = RuntimeError(f"HTTP {code}")
    ex.code = code
    asked, scan, _, _ = scan_with(lambda c, n: ex, ABCD, secs=1000, width=1)
    gaps = [(b[1] - a[1]).total_seconds() for a, b in zip(asked, asked[1:])]
    assert gaps[0] >= 60 and gaps[1] >= 120 and gaps[2] >= 240 and max(gaps) <= 305 and scan["refused"] >= 4


def test_summary_shows_per_stock_gap():
    s = {**live.new_scan(), "asked": 8, "ok": 4, "seen": {0: [0, 60, 360]}, "lag": [0.4]}
    out = live.scan_summary(s)
    assert out["每檔更新最長秒"] == 300 and out["每檔更新超過150秒%"] == 50 and out["單次成功率%"] == 50
    assert out["抓到資料到推播中位數秒"] == 0.4


# ---------- 連線 ----------
@pytest.fixture
def server():
    st = {"conns": 0, "cookies": [], "body": [], "close_next": False}

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def setup(self):
            st["conns"] += 1
            super().setup()
        def log_message(self, *a): pass
        def do_GET(self):
            st["cookies"].append(self.headers.get("Cookie"))
            if self.path == "/slow":
                time.sleep(0.5)
            code = 404 if self.path == "/404" else 302 if self.path == "/go" else 200
            body = st["body"].pop(0) if st["body"] and "api" in self.path else b'{"msgArray":[{"c":"2330"}]}'
            self.send_response(code)
            if code == 302:
                self.send_header("Location", "/ok")
            self.send_header("Set-Cookie", "S=1; Path=/")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            if st["close_next"]:                       # 沒預告就關線，像對方閒置斷線
                st["close_next"], self.close_connection = False, True
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    st["url"] = f"http://127.0.0.1:{srv.server_address[1]}"
    yield st
    srv.shutdown()


def get(op, url, timeout=2):
    import urllib.request
    with op.open(urllib.request.Request(url), timeout=timeout) as r:
        return r.read()


def test_connection_is_reused_with_cookie(server):
    op = live.KeepAlive()
    for _ in range(3):
        assert b"2330" in get(op, server["url"] + "/ok")
    assert server["conns"] == 1 and server["cookies"] == [None, "S=1", "S=1"]
    assert b"2330" in get(op, server["url"] + "/go")


def test_reconnects_when_server_closed_idle_connection(server):
    op = live.KeepAlive()
    server["close_next"] = True
    get(op, server["url"] + "/ok")
    time.sleep(0.05)
    assert b"2330" in get(op, server["url"] + "/ok") and server["conns"] == 2


def test_timeout_drops_connection_and_404_raises(server):
    op = live.KeepAlive()
    with pytest.raises(TimeoutError):
        get(op, server["url"] + "/slow", timeout=0.1)
    assert op.stage == "read" and op.conn is None       # 逾時的連線不能再用，不然會讀到上一個請求的回應
    assert b"2330" in get(op, server["url"] + "/ok")
    with pytest.raises(live.urllib.error.HTTPError):
        get(op, server["url"] + "/404")


def test_blank_body_is_retried_and_requests_are_spaced(server, monkeypatch):
    waits = []
    m = live.Mis(sleep=waits.append)
    m.ready, m.API = True, [server["url"] + "/api"]
    server["body"] = [b"\r\n" * 21]
    _, arr = m.fetch(["tse_2330.tw"])
    assert arr == [{"c": "2330"}] and m.retry_kinds == {"empty": 1} and waits == [1.5]
    m.fetch(["tse_2330.tw"])
    assert len(waits) == 2 and 1.5 < waits[1] <= m.GAP   # 接著問要先隔開
    assert m.summary()["請求數"] == 3 and m.summary()["成功"] == 2


def test_fetch_once_does_not_retry():
    m = live.Mis(sleep=lambda s: None)
    m.ready = True

    class Op:
        n = 0
        def open(self, req, timeout=None):
            self.n += 1
            raise TimeoutError("timed out")
    op = Op()
    while not m.idle.empty():
        m.idle.get()
    m.idle.put(op)
    with pytest.raises(TimeoutError):
        m.fetch_once(["tse_2330.tw"])
    assert op.n == 1 and m.op is not op           # 掃描用自己的連線，不佔候選股輪詢的主連線
