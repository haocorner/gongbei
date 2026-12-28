"""蒙地卡羅重播影子（2026-12-28）：合成 reviews 驗分類/校準/門檻/確定性。"""
from dt.research import mc_replay


def _row(result, net=1.0, entry=100.0, stop=98.0, target=102.6):
    return {"result": result, "netPct": net, "entry": entry,
            "stop": stop, "target": target}


def test_empty():
    r = mc_replay({})
    assert r["n"] == 0 and r["ready"] is False and r["ev"] is None


def test_classification_and_exclusions():
    reviews = {"2026-12-24": {
        "longs": [_row("target"), _row("trail"), _row("stop", -2.0),
                  _row("both", -2.0), _row("close", 0.3), _row("breakeven", 0.0),
                  _row("miss"), _row("gap"), _row("openskip"), _row("nodata")],
        "shorts": []}}
    r = mc_replay(reviews, n_paths=200)
    assert r["n"] == 6
    assert r["targetFirst"] == 2 and r["stopFirst"] == 2
    assert r["neither"] == 2 and r["decisive"] == 4
    assert r["ready"] is False  # 判定 <20


def test_calibration_rr13():
    # rr = 2.6/2.0 = 1.3 → 無漂移基準 1/2.3 ≈ 43.5%
    reviews = {"2026-12-24": {"longs": [_row("target")] * 10 + [_row("stop", -2.0)] * 10,
                               "shorts": []}}
    r = mc_replay(reviews, n_paths=500)
    assert r["calib"]["predPct"] == 43.5
    assert r["calib"]["actualPct"] == 50.0
    assert r["n"] == 20 and r["decisive"] == 20 and r["ready"] is True


def test_seed_deterministic():
    reviews = {"2026-12-24": {"longs": [_row("target"), _row("stop", -2.0),
                                         _row("close", 0.5)], "shorts": []}}
    a = mc_replay(reviews, n_paths=300)
    b = mc_replay(reviews, n_paths=300)
    assert a == b
