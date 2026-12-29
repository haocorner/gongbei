"""跌深反彈短打影子 A/B/C（2026-12-29）：正例觸發結算、近失例不追。"""
import datetime

from dt import research


def _snaps(closes, values=None, inst_net=1000):
    snaps, d = [], datetime.date(2026, 9, 1)
    values = values or [3e8] * len(closes)
    for i, c in enumerate(closes):
        while d.weekday() >= 5:
            d += datetime.timedelta(days=1)
        prev = closes[i - 1] if i else c
        q = {"code": "1234", "name": "測試", "market": "TWSE",
             "open": prev, "high": max(prev, c) * 1.005,
             "low": min(prev, c) * 0.995, "close": c,
             "volume": 1000, "value": values[i], "prev_close": prev}
        snaps.append({"date": d.isoformat(), "quotes": {"1234": q},
                      "inst": {"1234": {"foreign": inst_net, "trust": 0}}})
        d += datetime.timedelta(days=1)
    return snaps


def _path():
    # 40 日緩跌 100→72（跌深），止跌後站回 MA5，再反彈 5 日
    closes = [100.0] * 25 + [100 - i * 2.0 for i in range(1, 16)]  # 急跌至 70
    closes += [70.5, 71.0, 71.5, 72.0, 72.5]              # 止跌站回 MA5
    closes += [75.5, 77, 79, 81, 83]                      # 進場後反彈
    return closes


def test_rebound_pool_and_settle(monkeypatch):
    closes = _path()
    snaps = _snaps(closes, values=[3e8] * 44 + [4.5e8] + [3e8] * 5)
    # 觸發日設為前向起點，確保事件被記錄
    monkeypatch.setattr(research, "RB_START", snaps[44]["date"])
    out = research.rebound_shadow(snaps)
    assert out["groups"]["A"]["n"] >= 1
    assert out["groups"]["A"]["avgPct"] is not None


def test_rebound_no_chase_gap_up(monkeypatch):
    closes = _path()
    closes[45] = closes[44] * 1.09        # 隔日跳空大漲，站不穩 proxy 擋下
    snaps = _snaps(closes, values=[3e8] * 44 + [4.5e8] + [3e8] * 5)
    snaps[45]["quotes"]["1234"]["open"] = closes[44] * 1.08
    monkeypatch.setattr(research, "RB_START", snaps[44]["date"])
    out = research.rebound_shadow(snaps)
    assert out["groups"]["A"]["n"] == 0


def test_rebound_flat_not_pool():
    out = research.rebound_shadow(_snaps([100.0] * 60))
    assert out["poolN"] == 0 and out["groups"]["A"]["n"] == 0


def test_rebound_agg_pf():
    agg = research._rb_agg([3.0, -1.0, 2.0, -1.0])
    assert agg["n"] == 4 and agg["pf"] == 2.5 and agg["payoff"] == 2.5
