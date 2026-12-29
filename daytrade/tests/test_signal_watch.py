"""盤勢燈號、候選分級、新舊策略並排（2026-12-29 使用者拍板，只顯示與記錄）。"""
import copy
import json

from dt import perf, review, signal_watch as sw

RC = review.review_cfg({})


def _bar(c, pc, vol=1000.0, hi=None, lo=None, mkt="TWSE", val=1e8):
    return {"open": pc, "high": hi or max(c, pc), "low": lo or min(c, pc), "close": c, "prev_close": pc, "change": c - pc,
            "volume": vol, "value": val, "market": mkt, "name": "x"}


def _market(step, n=30, val=1e8):
    snaps, tx, c = [], {}, 100.0
    for i in range(n):
        pc, c = c, c * (1 + step)
        d = f"2026-11-{i + 1:02d}"
        snaps.append({"date": d, "quotes": {"1101": _bar(c, pc, val=val * (1 + i / 100)), "8001": _bar(c, pc, mkt="TPEX", val=val * (1 + i / 100))}, "inst": {}})
        tx[d] = c * 100
    return snaps, tx


def test_light_direction_and_missing_data():
    up, tx = _market(0.01)
    L = sw.market_light(up, tx, night=0.5)
    assert (L["label"], L["score"], L["asof"], L["night"]) == ("做多", 4, "2026-11-30", 0.5)
    dn, tx2 = _market(-0.01)
    assert sw.market_light(dn, tx2)["label"] == "做空"
    assert sw.market_light(up[-20:], tx) is None                                  # 快照太少
    assert sw.market_light(up, {d: v for d, v in tx.items() if d < "2026-11-30"}) is None   # 加權還沒更新到同一天


def test_light_ignores_taiex_after_asof():
    up, tx = _market(0.01)
    assert sw.market_light(up, {**tx, "2026-12-01": 1.0}) == sw.market_light(up, tx)


def _hist(closes):
    return [_bar(c, p) for p, c in zip([closes[0]] + closes, closes)]


def test_stage():
    assert sw.stage(_hist([100.0] * 20)) is None
    assert sw.stage(_hist([100.0] * 25 + [120.0])) == "漲多"
    assert sw.stage(_hist([100.0 - i * 0.2 for i in range(25)] + [101.0])) == "剛發動"
    assert sw.stage(_hist([100.0] * 18 + [105, 107, 106, 104, 102, 101, 102, 103])) == "回測不破"
    assert sw.stage(_hist([100.0 - i * 0.2 for i in range(30)])) == "其他"


def test_inst_flow():
    flat, i = _hist([100.0] * 10), lambda f, t: {"foreign": f, "trust": t}
    assert sw.inst_flow(flat, [i(10, 0)] * 5) == ("連續買超", 1.0)
    assert sw.inst_flow(flat, [i(0, -10)] * 5)[0] == "連續賣超"
    assert sw.inst_flow(flat, [i(10, -10)] * 5)[0] == "不明顯"
    assert sw.inst_flow(_hist([100.0] * 5 + [99, 98, 97, 96, 95.0]), [i(50, 0)] * 5)[0] == "逆勢承接"
    assert sw.inst_flow(_hist([100.0] * 5 + [101, 102, 103, 104, 105.0]), [i(-50, 0)] * 5)[0] == "漲但法人賣"
    big = [_bar(100.0, 100.0, vol=2e7) for _ in range(6)]
    assert sw.inst_flow(big, [i(0, 0)] * 4 + [i(0, 4e6)])[0] == "疑似被動大單"
    assert sw.inst_flow(flat, [i(1, 1)] * 4 + [None]) == (None, None)             # 當天法人還沒公布：不硬判


def test_grade_mirrors_for_short():
    bull, bear = {"label": "做多"}, {"label": "做空"}
    assert sw.grade(bull, "剛發動", 5, 3)[:2] == ("A", 4)
    assert sw.grade(bull, "漲多", None, 2)[:2] == ("C", 0)
    assert sw.grade(bear, "漲多", -5, 3, short=True)[:2] == ("A", 4)
    assert sw.grade(bull, "漲多", None, 1, short=True)[:2] == ("C", 0)
    assert sw.grade(None, "漲多", None, 1) == (None, None, [])


def test_annotate_keeps_picks_and_order():
    snaps, tx = _market(0.01)
    p = lambda c, r: {"symbol": c, "rank": r, "volumeRatio": 3, "entryPrice": 1, "tags": ["爆量"], "reason": "r"}
    res = {"picks": [p("1101", 1), p("8001", 2)], "shorts": {"picks": [p("1101", 1)]}, "funnel": [("a", 1)]}
    old = copy.deepcopy(res)
    assert sw.annotate(res, snaps, tx)["label"] == "做多"
    new = {"light", "stage", "instType", "instNet5", "grade", "gradePts", "gradeWhy"}
    strip = lambda x: {k: v for k, v in x.items() if k not in new}
    assert [strip(x) for x in res["picks"]] == old["picks"] and [strip(x) for x in res["shorts"]["picks"]] == old["shorts"]["picks"]
    assert res["funnel"] == old["funnel"] and res["picks"][0]["grade"]
    assert sw.annotate(None, snaps, tx) is None
    assert sw.annotate({"picks": [p("9999", 1)], "shorts": None}, snaps[-3:], tx) is None    # 資料不足不丟例外


def test_notify_text_unchanged_by_labels():
    from dt import output
    from dt.debug import Run
    snaps, tx = _market(0.01)
    pk = {"symbol": "1101", "name": "台泥", "sector": "水泥", "rank": 1, "entryPrice": 10, "stopPrice": 9.7, "targetPrice": 10.5, "riskReward": 1.6,
          "volumeRatio": 3.0, "tags": [], "reason": "r"}
    res = {"picks": [dict(pk)], "shorts": {"picks": [dict(pk)]}, "latest_date": "2026-11-30", "gap": None}
    a = output.notify_text("2026-12-01", res, None, [], Run("t"), filt={})
    sw.annotate(res, snaps, tx)
    assert output.notify_text("2026-12-01", res, None, [], Run("t"), filt={}) == a


def _r(d, light, stage, net, **k):
    return {"date": d, "light": light, "stage": stage, "grade": "A", "netPct": net, "holdPct": net - 1, "entry": 100.0, "close": 100.0, **k}


def test_hold_net_and_compare():
    r = {"entry": 100.0, "close": 98.0, "netPct": 1.0}
    assert 1.4 < sw.hold_net(r, RC, short=True) < 1.6 and -2.5 < sw.hold_net(r, RC) < -2.3
    assert sw.hold_net({**r, "netPct": None}, RC) is None
    rows = [_r("2026-12-29", "做多", "漲多", 9), _r("2026-12-30", "做多", "漲多", 2, mktOpen=1.0), _r("2026-12-30", "做空", "其他", -1, mktOpen=0.3),
            _r("2026-12-31", "休息", "漲多", 4, mktOpen=None), {"date": "2026-12-31", "netPct": 5}]
    c = sw.compare(rows, perf.stats, short=True)
    v = {x["label"]: x for x in c["versions"]}
    assert c["n"] == 3 and v["原始（現行）"]["plan"]["trades"] == 3 and v["原始（現行）"]["hold"]["avg"] == 0.67
    assert v["盤前偏多日不做"]["plan"]["trades"] == 2 and v["只做漲多後轉弱"]["plan"]["avg"] == 3 and v["大盤沒開高才做"]["plan"]["trades"] == 1
    assert [x["plan"]["trades"] for x in v["原始（現行）"]["byLight"]] == [1, 1, 1]
    assert sw.compare([], perf.stats)["n"] == 0


def test_light_record():
    L = lambda k: {"label": k, "score": 0}
    r = sw.light_record({"2026-12-29": L("做多"), "2026-12-30": L("做多"), "2026-12-31": L("做空"), "2027-01-04": L("做空"), "2027-01-05": L("休息")},
                        {"2026-12-30": -1.0, "2026-12-31": -2.0, "2027-01-04": 0.0, "2026-12-29": 3.0})
    assert [(g["days"], g["hit"]) for g in r["groups"]] == [(1, 0), (0, None), (2, 1)]
    assert r["days"][0] == {"date": "2027-01-05", "label": "休息", "score": 0, "chg": None}


def test_perf_build_reads_archived_labels(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for d in ("data/picks", "data/reviews", "docs"):
        (tmp_path / d).mkdir(parents=True)
    p = {"symbol": "1101", "name": "台泥", "rank": 1, "entryPrice": 100, "stopPrice": 98, "targetPrice": 104, "stage": "漲多", "instType": None, "grade": "B"}
    r = {"symbol": "1101", "result": "close", "entry": 100, "stop": 98, "target": 104, "open": 101, "high": 102, "low": 99, "close": 99, "netPct": 0.5, "net": 500}
    for d, light in (("2026-12-29", None), ("2026-12-30", {"label": "做空", "score": -2})):
        (tmp_path / f"data/picks/{d}.json").write_text(json.dumps({"tradeDate": d, "picks": [], "shorts": [p], "light": light}))
        (tmp_path / f"data/reviews/{d}.json").write_text(json.dumps({"date": d, "longs": [], "shorts": [r]}))
    (tmp_path / "data/taiex_hist.json").write_text(json.dumps([["2026-12-29", 100.0], ["2026-12-30", 99.0]]))
    out = perf.build({}, str(tmp_path / "docs"))["signalWatch"]
    assert out["light"]["groups"][2] == {"label": "做空", "days": 1, "hit": 1, "avg": -1.0}
    assert out["short"]["n"] == 1 and out["short"]["versions"][0]["hold"]["trades"] == 1 and out["long"]["n"] == 0
