"""ATR 移動出場 A/B＋TTM Squeeze 影子 A/B/C（2026-12-30）：正例觸發結算、近失例不計。"""
import datetime

from dt import research, swingtrack


def _snaps(closes, values=None, inst_net=1000, spread=0.005):
    snaps, d = [], datetime.date(2026, 9, 1)
    values = values or [3e8] * len(closes)
    for i, c in enumerate(closes):
        while d.weekday() >= 5:
            d += datetime.timedelta(days=1)
        prev = closes[i - 1] if i else c
        q = {"code": "1234", "name": "測試", "market": "TWSE",
             "open": prev, "high": max(prev, c) * (1 + spread),
             "low": min(prev, c) * (1 - spread), "close": c,
             "volume": 1000, "value": values[i], "prev_close": prev}
        snaps.append({"date": d.isoformat(), "quotes": {"1234": q},
                      "inst": {"1234": {"foreign": inst_net, "trust": 0}}})
        d += datetime.timedelta(days=1)
    return snaps


def _squeeze_path():
    # 40 日窄幅盤整（壓縮）→ 突破釋放 → 隔日進場後續漲
    closes = [100.0] * 40 + [103.0] + [104.0, 106.0, 108.0, 110.0, 112.0]
    return closes


def test_squeeze_trigger_and_settle(monkeypatch):
    closes = _squeeze_path()
    values = [3e8] * 40 + [6e8, 6e8] + [3e8] * 4  # 突破與釋放日量增 2 倍 → B/C 也計
    snaps = _snaps(closes, values=values)
    monkeypatch.setattr(research, "SQ_START", snaps[40]["date"])
    out = research.squeeze_shadow(snaps)
    assert out["groups"]["A"]["n"] >= 1
    assert out["groups"]["B"]["n"] >= 1
    assert out["groups"]["C"]["n"] >= 1          # 法人買超
    assert out["groups"]["A"]["avgPct"] > 0


def test_squeeze_no_breakout_no_event(monkeypatch):
    # 壓縮後釋放但收盤沒突破區間上緣（往下釋放）→ 不計
    closes = [100.0] * 40 + [97.0] + [96.0] * 5
    snaps = _snaps(closes)
    monkeypatch.setattr(research, "SQ_START", snaps[40]["date"])
    out = research.squeeze_shadow(snaps)
    assert out["groups"]["A"]["n"] == 0


def test_squeeze_pool_lists_compressed():
    out = research.squeeze_shadow(_snaps([100.0] * 45))
    assert out["poolN"] == 1 and out["pool"][0]["sqDays"] >= 6
    assert out["groups"]["A"]["n"] == 0          # 未釋放不灌樣本


def test_squeeze_wide_range_not_pool():
    # 大幅震盪不是壓縮
    closes = [80.0 + 2 * i for i in range(45)]   # 持續趨勢上漲，布林張開非壓縮
    out = research.squeeze_shadow(_snaps(closes))
    assert out["poolN"] == 0


def _ser(closes, spread=0.01):
    return [(i, c, c * (1 + spread), c * (1 - spread)) for i, c in enumerate(closes)]


def test_chandelier_exits_and_k_order():
    # 進場 100，漲到 120 後回落；k=2.5 應比 k=3.0 早出場、回吐較小
    closes = [100.0] * 25 + [104, 108, 112, 116, 120, 117, 114, 111, 108, 105] + [105.0] * 10
    ser = _ser(closes)
    a = swingtrack._exit_sim(ser, 24, 100.0, 90.0, "ch25")
    b = swingtrack._exit_sim(ser, 24, 100.0, 90.0, "ch30")
    assert a and b and a["reason"] == "ch25" and b["reason"] == "ch30"
    assert a["hold"] <= b["hold"] and a["ret"] >= b["ret"]
    assert a["giveback"] <= b["giveback"]


def test_chandelier_locked_limit_down_defers():
    closes = [100.0] * 25 + [110.0, 99.0, 95.0] + [95.0] * 17
    ser = _ser(closes)
    # 第 26 日鎖跌停（高低收同價、跌 10%）：當日不結算，順延次日
    ser[26] = (26, 99.0, 99.0, 99.0)
    out = swingtrack._exit_sim(ser, 24, 100.0, 80.0, "ch25")
    assert out and out["hold"] >= 3


def test_chandelier_initial_stop_still_applies():
    closes = [100.0] * 25 + [97.0, 94.0] + [94.0] * 18
    out = swingtrack._exit_sim(_ser(closes), 24, 100.0, 95.0, "ch30")
    assert out and out["reason"] == "stop" and out["ret"] < 0
