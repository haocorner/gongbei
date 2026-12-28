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


def scan_with(plan, chunks, cost=0, rounds=1):
    """plan(chunk, 第幾次問) 回傳例外或 None。回傳（問的順序、scan、mon）。"""
    clock, asked, n = Clock(), [], {}
    mon, scan = live.Monitor({}, live.live_cfg({})), live.new_scan()

    class M:
        def fetch_once(self, chunk):
            c = chunk[0]
            asked.append(c)
            n[c] = n.get(c, 0) + 1
            clock.tick(cost)
            ex = plan(c, n[c])
            if ex:
                raise ex
            return b"", [row(x) for x in chunk]
        fetch = None
    for _ in range(rounds):
        live.scan_universe(mon, M(), chunks, clock.now, scan)
    return asked, scan, mon


def test_failed_chunk_goes_last_and_everyone_gets_a_turn():
    asked, scan, mon = scan_with(lambda c, n: TimeoutError() if c in "AB" and n == 1 else None, [["A"], ["B"], ["C"], ["D"]])
    assert asked == ["A", "B", "C", "D", "A", "B"]
    assert set(mon.quotes) == {"A", "B", "C", "D"} and scan["rescued"] == 2 and scan["failed_chunks"] == 0


def test_budget_stops_round_and_start_rotates():
    asked, scan, _ = scan_with(lambda c, n: None, [["A"], ["B"], ["C"], ["D"]], cost=20, rounds=2)
    assert asked == ["A", "B", "C", "B", "C", "D"]     # 每輪 45 秒內只夠 3 批；第二輪換 B 開頭，D 不會永遠輪不到
    assert live.scan_summary(scan)["批次成功率%"] == 75


@pytest.mark.parametrize("code", [403, 429])
def test_refusal_stops_the_round(code):
    ex = RuntimeError(f"HTTP {code}")
    ex.code = code
    asked, scan, _ = scan_with(lambda c, n: ex, [["A"], ["B"], ["C"]])
    assert asked == ["A"] and scan["refused"] == 1     # 被拒絕就停，不硬敲


def test_summary_shows_per_stock_gap():
    s = {**live.new_scan(), "rounds": 2, "chunks": 8, "failed_chunks": 4, "gaps": [60], "seen": {"A": [0, 60, 360]}}
    out = live.scan_summary(s)
    assert out["每檔更新最長秒"] == 300 and out["每檔更新超過150秒%"] == 50 and out["批次成功率%"] == 50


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
    m.op = Op()
    with pytest.raises(TimeoutError):
        m.fetch_once(["tse_2330.tw"])
    assert m.op.n == 1
