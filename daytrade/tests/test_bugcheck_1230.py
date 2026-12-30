"""2026-12-30 全面檢查找到的 bug。"""
import types
from datetime import datetime

import pytest

import run as R
from dt import extra, live, research, store
from dt.debug import TZ, Run, StepError


# ---------- 櫃買當沖名單下載失敗 ----------
def _fetch(monkeypatch, tmp_path, fail=()):
    """跑一次 fetch_extra：2330 上市、6488 上櫃都可當沖，1101 上市不可當沖；fail 裡的來源當成逾時。"""
    monkeypatch.chdir(tmp_path)
    store.save({"date": "2026-12-29", "quotes": {c: {"market": m, "close": 10, "volume": 1} for c, m in
                                                 (("2330", "TWSE"), ("1101", "TWSE"), ("6488", "TPEX"), ("5555", "TPEX"))}})
    data = {"twse_daytrade": [{"Code": "2330"}], "tpex_daytrade": [{"證券代號": "6488", "暫停現股賣出後現款買進當沖註記": "*"}],
            "tpex_valuation": [{"SecuritiesCompanyCode": "6488", "PriceEarningRatio": "20", "PriceBookRatio": "2", "YieldRatio": "1"}],
            "twse_sector": [{"公司代號": c, "實收資本額": "100000000"} for c in ("2330", "1101")],
            "tpex_sector": [{"SecuritiesCompanyCode": c, "Paidin.Capital.NTDollars": "100000000"} for c in ("6488", "5555")]}

    def first(st, cfg, key, **kw):
        if key in fail or key not in data:
            raise StepError("逾時")
        return data[key], "u", {}
    monkeypatch.setattr(extra, "fetch_first", first)
    monkeypatch.setattr(extra, "fetch_tdcc", lambda *a: None)
    return extra.fetch_extra(Run("extra"), {"endpoints": {k: ["u"] for k in data}})["stocks"]


def test_failed_tpex_list_does_not_ban_every_otc_stock(monkeypatch, tmp_path):
    ok = _fetch(monkeypatch, tmp_path)
    assert (ok["2330"]["dt"], ok["1101"]["dt"], ok["6488"]["dt"], ok["5555"]["dt"]) == (True, False, True, False)
    bad = _fetch(monkeypatch, tmp_path, fail=("tpex_daytrade", "tpex_valuation"))
    assert bad == ok                                            # 沿用上次，連暫停先賣後買、本益比都還在
    again = _fetch(monkeypatch, tmp_path, fail=("tpex_daytrade",))
    assert again["6488"]["dt"] is True                          # 連續失敗也不會丟


def test_failed_list_without_history_means_unknown(monkeypatch, tmp_path):
    s = _fetch(monkeypatch, tmp_path, fail=("tpex_daytrade",))
    assert "dt" not in s["6488"] and s["1101"]["dt"] is False   # 不知道就不寫，選股時視為無資料


# ---------- 排程晚到、過了午夜才選股 ----------
@pytest.mark.parametrize("hhmm,cut", [("00:50", False), ("04:59", False), ("06:10", True)])
def test_night_reselect_waits_for_us_close(monkeypatch, hhmm, cut):
    now = datetime.strptime("2026-12-30 " + hhmm, "%Y-%m-%d %H:%M").replace(tzinfo=TZ)
    monkeypatch.setattr(R, "datetime", type("D", (datetime,), {"now": classmethod(lambda c, tz=None: now)}))
    res = {"picks": [{"symbol": "1", "rank": 1}]}
    R.apply_outlook_cap(Run("screen"), {"outlook_filter": {"enabled": True, "tiers": [[-30, 0]]}}, res,
                        {"bias": {"score": -45}, "us": {"^SPX": {"date": "2026-12-29"}}}, "2026-12-30", types.SimpleNamespace(next=True), [])
    assert (res["picks"] == []) is cut


# ---------- 盤中 ----------
def test_gap_short_needs_a_real_trade():
    gap = {"rules": {"short_mode": "exhaust", "max_per_side": 5}, "universe": [{"symbol": "1111", "name": "A", "market": "TWSE", "prevClose": 100.0}]}
    g = live.GapWatch(gap, datetime(2026, 12, 30, tzinfo=TZ))
    g.armed = list(gap["universe"])
    msg = {"c": "1111", "z": "-", "b": "99.0_", "a": "100.5_", "g": "1_", "f": "1_", "y": "100", "o": "106", "h": "107", "l": "101"}
    mis = types.SimpleNamespace(fetch=lambda ex: (b"", [msg]))
    now = datetime(2026, 12, 30, 9, 30, tzinfo=TZ)
    assert g.watch(mis, now) == []                              # 只有掛單、還沒有人成交在昨收
    msg.update(z="100")
    assert [p["symbol"] for p in g.watch(mis, now)] == ["1111"]


# ---------- 影子紀錄 ----------
def test_orb_stop_only_counts_after_entry():
    bars = [["0901", 100], ["0910", 102], ["0920", 99], ["0930", 103], ["1300", 106]]   # 先跌破再突破
    assert research.orb_trade(bars) == round((106 / 103 - 1) * 100 - research.COST, 2)
    assert research.orb_trade(bars[:4] + [["1000", 99], ["1300", 106]]) == round((100 / 103 - 1) * 100 - research.COST, 2)


def _bar(o, h, lo, c):
    return {"open": o, "high": h, "low": lo, "close": c}


def test_squeeze_settles_after_locked_fifth_day():
    info = {"_lo": 80.0, "_atr": 20.0}
    flat = [_bar(100, 101, 99, 100)] * 4
    after = flat + [_bar(90, 90, 90, 90)]                       # 第 5 日鎖跌停，賣不掉
    assert research._sq_settle(100.0, after, info, 100.0) is None
    assert research._sq_settle(100.0, after + [_bar(88, 92, 87, 91)], info, 100.0) == round(-12 - research.RB_COST, 2)


def test_rebound_shadow_gap_through_stop_uses_open():
    info = {"stop": 95.0, "target1": 110.0, "_waveLow": 96.0, "_hi60": 150.0}
    assert research._rb_settle(100.0, [_bar(100, 101, 99, 100), _bar(90, 91, 89, 90)], info) == round(-10 - research.RB_COST, 2)


# ---------- 開盤前重啟：報告只發一次 ----------
@pytest.mark.parametrize("saved,n", [(None, 1), ("2026-12-08", 1), ("2026-12-09", 0)])
def test_preopen_report_not_sent_twice_on_restart(monkeypatch, tmp_path, saved, n):
    import json
    from tests.test_live import FakeClock, FakeMis, msg
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs/data").mkdir(parents=True)
    if saved:   # 前一個監控已經發過 saved 那天的報告
        (tmp_path / live.EVENTS_PATH).write_text(json.dumps({"date": saved, "events": [], "quotes": {}, "preopen": {"date": saved, "text": "已發"}}))
    sent, vol = [], [0]
    monkeypatch.setattr(live, "dc_send", lambda text, *a, **k: sent.append(k.get("category")) or True)
    monkeypatch.setattr(live, "fetch_fut_quote", lambda *a, **k: None)
    clock = FakeClock(datetime(2026, 12, 9, 8, 50, tzinfo=TZ))

    def script(t):
        vol[0] += 10
        return [msg("AAA", "101", vol[0])]
    live.run_live({"live": {"watch": ["AAA"], "end": "09:05"}}, None, sleep=clock.sleep, now_fn=clock.now, mis=FakeMis(clock, script))
    assert sent.count("report") == n
