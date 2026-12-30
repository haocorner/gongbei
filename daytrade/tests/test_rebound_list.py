"""跌深好股名單（2026-12-29）：階段、進場價、好股條件、合約負債、紀錄；壞掉不影響網站。"""
import json
import os
from datetime import datetime, timedelta

import pytest

from dt import disposal, rebound
from dt.debug import TZ, Run
from dt.strategies.panel import Panel

GOOD = {"eps": 4.0, "revYoY": 30.0, "revCumYoY": 20.0, "pe": 14.0}
DROP = [100.0] * 60 + [100 - i * 3.0 for i in range(1, 16)]          # 60 天平盤後 15 天急跌到 55


def snaps_of(paths):
    """paths：{代號: 收盤列}；開＝前收、高低各外加 0.5%，成交量與成交值固定。"""
    n = len(next(iter(paths.values())))
    days = disposal.next_trading_days("2026-05-01", n)
    out = []
    for i, d in enumerate(days):
        q = {}
        for c, cl in paths.items():
            pc = cl[i - 1] if i else cl[0]
            v = 3000000
            q[c] = {"code": c, "name": "測" + c, "market": "TWSE", "open": pc, "high": max(pc, cl[i]) * 1.005, "low": min(pc, cl[i]) * 0.995,
                    "close": cl[i], "volume": v, "value": 3e8, "prev_close": pc, "change": cl[i] - pc}
        out.append({"date": d, "quotes": q, "inst": {}, "meta": {}})
    return out


def stage(cl):
    p = Panel(snaps_of({"1234": cl}), {})
    x = rebound.tech(p.bars["1234"], p.T - 1)
    return x and x["stage"]


def one(cl, ext=GOOD, **kw):
    return rebound.scan(Panel(snaps_of({"1234": cl}), {"1234": "測試業"}), {"1234": ext}, kw.pop("excl", {}), **kw)


def test_stages_follow_the_turn():
    assert stage([100.0] * 80) is None                                 # 沒跌深
    assert stage(DROP) == "falling"                                    # 還在破底
    assert stage(DROP + [55.4, 55.2, 55.5]) == "base"                  # 不破底、還沒轉強
    turn = DROP + [55.4, 55.2, 55.5, 56.5, 57.5, 58.5]
    assert stage(turn) == "turn"
    assert stage(turn + [64, 68, 71, 72]) == "confirm"                 # 站上月線
    assert stage(turn + [66, 72, 78, 84]) == "gone"                    # 跌幅已收復一半


def test_trigger_price_is_exact():
    """收盤過了觸發價：站上 5 日線且 5 日線上彎；差一點就不成立。"""
    cl = DROP + [55.4, 55.2, 55.5]
    p = Panel(snaps_of({"1234": cl}), {})
    trig = rebound.tech(p.bars["1234"], p.T - 1)["trigger"]
    for px, ok in ((trig * 1.002, True), (trig * 0.998, False)):
        q = Panel(snaps_of({"1234": cl + [px]}), {})
        todo = rebound.tech(q.bars["1234"], q.T - 1)["todo"]
        assert (not {"收盤站上 5 日線", "5 日線止跌上彎"} & set(todo)) is ok


def test_fib_prices():
    """進場＝反彈回檔 0.5～0.618、出場＝跌幅回升 0.382／0.5／0.618；停損從上緣算最多 10%。"""
    r = one(DROP + [55.4, 55.2, 55.5, 58, 61, 60.5, 62])["rows"][0]
    e, lo, hi = r["plan"], 55 * 0.995, 100 * 1.005
    top = 62 * 1.005
    assert e["buyWhy"] == "反彈回檔 0.5～0.618" and e["buyHigh"] == pytest.approx(top - (top - lo) * .5, abs=.1)
    assert e["buyLow"] == pytest.approx(top - (top - lo) * .618, abs=.11)
    assert [z["fib"] for z in e["exits"]] == [.382, .5, .618]
    assert [z["px"] for z in e["exits"]] == pytest.approx([lo + (hi - lo) * f for f in (.382, .5, .618)], abs=.11)
    assert r["state"] == "pullback" and r["close"] > e["chase"]
    near = one(DROP + [55.4, 55.2, 55.5])["rows"][0]["plan"]            # 還沒反彈：低點附近
    assert near["buyWhy"] == "低點附近" and near["buyLow"] == pytest.approx(lo, abs=.1)
    for tail in ([55.4, 55.2, 55.5], [56, 58, 61, 62, 63, 64], [60, 66, 70, 69, 68, 67]):
        e = one(DROP + tail)["rows"][0]["plan"]
        assert e["stop"] < e["buyLow"] < e["buyHigh"] <= e["chase"] + .1 and e["exits"][0]["px"] > e["buyHigh"] and -10.1 <= e["loss"] < 0
        assert not e["tight"] and any((z["px"] - e["chase"]) / (e["chase"] - e["stop"]) >= 1.4 for z in e["exits"])   # 1.5 倍，扣掉跳動單位誤差


def test_agreement_with_averages():
    assert rebound.agree([("月線", 100), ("季線", 120), ("前高", 100.5), ("前高", 99.5)], 100.2) == ["月線", "前高"]
    assert rebound.agree([("月線", 100)], 95, 99.5) == ["月線"] and rebound.agree([("月線", 100)], 95) == []


def test_good_stock_filter_and_missing_data():
    cl = DROP + [55.4, 55.2, 55.5]
    assert [r["code"] for r in one(cl)["rows"]] == ["1234"]
    for bad in ({**GOOD, "eps": -1.0}, {**GOOD, "revYoY": -5.0}):
        r = one(cl, bad)
        assert not r["rows"] and not r["nodata"]
    r = one(cl, {"eps": 3.0, "pe": 10.0})
    assert not r["rows"] and r["nodata"][0]["miss"] == ["單月營收", "累計營收"]
    assert not one(cl, excl={"twse_punish": ["1234"]})["rows"] and not one(cl, risky={"1234"})["rows"]


def test_orders_stand_in():
    rows = [{"date": "2026-09-30", "type": "CurrentContractLiabilities", "origin_name": "合約負債", "value": 3e8},
            {"date": "2026-09-30", "type": "CurrentContractLiabilities_per", "origin_name": "合約負債", "value": 9.0},
            {"date": "2025-09-30", "type": "CurrentContractLiabilities", "origin_name": "合約負債", "value": 2e8},
            {"date": "2026-09-30", "type": "Inventories", "origin_name": "存貨", "value": 5e8}]
    q = rebound.parse_orders(rows)
    assert rebound.orders_view({"q": q}) == {"q": "2026Q3", "v": 3.0, "yoy": 50}
    assert rebound.orders_view({"q": {}}) is None and rebound.orders_view(None) is None
    assert [rebound.latest_quarter(d) for d in ("2026-12-29", "2026-08-20", "2026-05-20", "2026-04-02", "2026-02-01")] == \
        ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"]


def test_fetch_orders_caches_and_stops_on_failure(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg, asked = {"endpoints": {"finmind_balance": ["http://x/{code}?{start}"]}}, []
    ok = {"status": 200, "data": [{"date": "2026-09-30", "type": "A", "origin_name": "合約負債", "value": 1e8}]}
    monkeypatch.setattr(rebound, "_get", lambda u: asked.append(u) or ok)
    with Run("t").step("t") as st:
        rebound.fetch_orders(st, cfg, ["1111", "2222"], "2026-12-29", gap=0)
        rebound.fetch_orders(st, cfg, ["1111", "2222"], "2026-12-30", gap=0)
        assert len(asked) == 2                                          # 有這一季就不再問

        def boom(u):
            asked.append(u)
            raise OSError("連不上")
        monkeypatch.setattr(rebound, "_get", boom)
        doc = rebound.fetch_orders(st, cfg, ["1111", "3333", "4444", "5555"], "2026-12-30", gap=0)
        assert len(asked) == 4 and "3333" not in doc and doc["1111"]["q"]
        monkeypatch.setattr(rebound, "_get", lambda u: {"status": 200, "data": []})
        assert "3333" not in rebound.fetch_orders(st, cfg, ["3333"], "2026-12-30", gap=0)     # 空的回應不能當成沒單列
    assert not st.warnings


@pytest.mark.parametrize("after,want", [
    ([(100, 101, 99, 100), (101, 121, 100, 120)], 20 - rebound.COST),     # 到目標 1
    ([(100, 101, 99, 100), (100, 125, 89, 95)], -10 - rebound.COST),      # 同一天都碰到：先算停損
    ([(100, 101, 99, 100), (85, 86, 84, 85)], -15 - rebound.COST),        # 跳空跌破：用開盤價算
    ([(106, 107, 105, 106)], "miss"),                                     # 一路在買進區上方
    ([(100, 101, 99, 100)], None)])                                       # 還沒結束
def test_settle(after, want):
    class B:
        k = [1.0] * 9
        o, h, l, c = (list(x) for x in zip((95, 96, 94, 95), *after))
    got = rebound.settle(B, 0, {"chase": 102, "stop": 90, "exits": [{"px": 120}]})
    assert got == (pytest.approx(want, abs=0.01) if isinstance(want, float) else want)


def test_daily_records_once_and_not_after_open(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    snaps = snaps_of({"1234": DROP + [55.4, 55.2, 55.5]})
    day = snaps[-1]["date"]
    eve = datetime.fromisoformat(day + "T18:00").replace(tzinfo=TZ)
    f = os.path.join(rebound.DIR, day + ".json")
    with Run("t").step("t") as st:
        out = rebound.daily(st, snaps, {}, {"1234": GOOD}, {}, {}, now=eve)
        assert out["rows"][0]["orders"] is None and out["track"]["days"] == 1
        first = json.load(open(f))
        assert first["late"] is False and first["rows"][0]["plan"]
        rebound.daily(st, snaps, {}, {}, {}, {}, now=eve + timedelta(days=5))     # 開盤後重跑不改紀錄
    assert json.load(open(f)) == first


PLAN = {"buyLow": 95, "buyHigh": 98, "buyWhy": "反彈回檔 0.5～0.618", "stop": 90, "chase": 99, "trigger": 104,
        "exits": [{"fib": .382, "px": 120, "agree": ["月線"]}, {"fib": .5, "px": 130, "agree": []}]}
ROW = {"code": "1234", "name": "測試", "stage": "turn", "turned": True, "close": 100, "plan": PLAN}


def fired(z, y=100, sent=None, **kw):
    return rebound.hits({**ROW, **kw}, {"code": "1234", "z": z, "y": y}, set() if sent is None else sent)


def test_alerts_three_events():
    assert fired(98.5) == [] and rebound.hits(ROW, {"z": 90, "y": 100, "est": True}, set()) == []     # 估的中間價不算
    (kind, text), = fired(98)
    assert kind == "rb_support" and all(w in text for w in ("現價 98", "參考進場 95～98", "停損 90", "不追價 99", "120（0.382・近月線）", "130（0.5）"))
    assert [k for k, _ in fired(89)] == ["rb_break"]                    # 一路跌穿只講跌破
    assert [k for k, _ in fired(121)] == ["rb_resist"] and "130" in fired(131)[0][1].split("\n")[0] and len(fired(131)) == 1
    assert "還沒轉強" in fired(97, stage="base")[0][1]
    assert fired(90, y=90) == [] and fired(120, y=121) == []            # 昨收早就在那一邊：不算新事件


def test_alerts_once_a_day():
    sent = set()
    assert fired(98, sent=sent) and not fired(97, sent=sent) and fired(90, sent=sent) and not fired(97, sent=sent)
    back = {tuple(json.loads(json.dumps(k))) for k in sent}             # 重啟讀回後也不重發
    assert not fired(98, sent=back) and not fired(89, sent=back)


def test_alert_prices_follow_ex_dividend():
    assert fired(93.3, y=95) == [] and fired(93, y=95)[0][0] == "rb_support"      # 98 × 0.95 = 93.1


def test_watch_list_only_fresh_and_turned():
    doc = {"date": "2026-12-29", "rows": [ROW, {**ROW, "code": "9999", "turned": False}]}
    assert list(rebound.watch_list(doc, "2026-12-30")) == ["1234"]
    assert rebound.watch_list(doc, "2026-12-31") == {} and rebound.watch_list(None, "2026-12-30") == {}


def test_monitor_uses_quotes_it_already_has():
    """全清單掃描的報價就會觸發，不多問任何一次；集合競價不算。"""
    from dt import live
    mon = live.Monitor({}, live.live_cfg({}))
    mon.rb = {"1234": ROW}
    asked = []

    class M:
        def fetch(self, exch):
            asked.append(exch)
            return b"", [{"c": "1234", "z": "98", "y": "100", "v": "10", "o": "100", "h": "100", "l": "98"}]
    at = lambda h, m: (lambda: datetime(2026, 12, 30, h, m, tzinfo=TZ))
    now = [at(10, 0)()]
    sc = live.Scanner(mon, M(), [["tse_1234.tw"]], lambda: now[0], live.new_scan())
    sc.pump(), sc.pump()                                   # 問、收
    assert len(asked) == 1 and [k for k, _ in mon.rb_new] == ["rb_support"]
    now[0] = at(10, 1)()
    sc.pump(), sc.pump()
    assert len(asked) == 2 and len(mon.rb_new) == 1
    mon.rb_check({"code": "1234", "z": 80, "y": 100}, at(13, 26)().timestamp())
    assert len(mon.rb_new) == 1


def test_alerts_go_to_rebound_channel_only(monkeypatch):
    from dt import live, output
    url = lambda n: "https://discord.com/api/webhooks/" + n
    for env, n in (("URL", "day"), ("ALERTS", "watch"), ("BIG", "big"), ("REBOUND", "reb"), ("OVERNIGHT", "on"), ("REPORT", "rep")):
        monkeypatch.setenv("DISCORD_WEBHOOK_" + env, url(n))
    posts = []
    monkeypatch.setattr(output, "post_discord", lambda text, username=None, url=None, category=None: posts.append((url, text)))
    monkeypatch.setattr(live, "_NFILT", None)
    texts = rebound.push_texts(fired(98) + fired(89) + fired(121))
    assert [k for k, _ in texts] == ["rb_support", "rb_break", "rb_resist"]
    for k, text in texts:
        live.dc_send(text, {"sent": 0, "dc_skipped": 0, "dc_fail": 0}, event=k)
    assert [u for u, _ in posts] == [url("reb")] * 3
    assert all(t[1:].startswith("【跌深好股】") for _, t in posts)         # 開頭就跟大盤的「📈 盤中反彈訊號」分得開


def test_each_alert_has_its_own_switch():
    from dt import notify_filter as nf
    for k in rebound.PUSH:
        off = nf._merge({"events": {k: False}})
        assert [nf.allow(off, x) for x in rebound.PUSH] == [x != k for x in rebound.PUSH] and nf.allow(off, "rebound")


def test_page_has_the_list():
    docs = os.path.join(os.path.dirname(__file__), "..", "..", "docs")
    js = open(os.path.join(docs, "app.js"), encoding="utf-8").read()
    assert '["rb", "📉 跌深好股"]' in js and "MARKET.rebound" in js and ".rbgrid" in open(os.path.join(docs, "index.html"), encoding="utf-8").read()
