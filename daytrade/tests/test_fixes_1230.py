"""2026-12-29 使用者選的六項：補法人缺口與提醒、頁面說明、合併訊號、成長策略等兩期、超跌反轉併入、買進上限。"""
import json
import os
from datetime import datetime

import run as RUN
import selfcheck as SC
from dt import store
from dt.debug import Run
from dt.strategies import accounts as AC, backtest as BT, base, engine, rules as R
from dt.strategies.panel import Panel
from test_strategies import _clean_regime, days, flat, make, noisy, world  # noqa: F401

CFG = {"keep_snapshots": 300, "request_delay": 0}
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def snaps_with_hole(n=8, hole=3):
    """上市 120 檔、上櫃 120 檔；第 0 天兩邊都還沒有法人，第 hole 天只缺上市。"""
    out = []
    for i, d in enumerate(days(n)):
        q = {str(1000 + k): {"market": "TWSE", "close": 10} for k in range(120)} | {str(5000 + k): {"market": "TPEX", "close": 10} for k in range(120)}
        ins = {c: {"foreign": i * 1000 + int(c), "trust": 0} for c, x in q.items() if i and not (i == hole and x["market"] == "TWSE")}
        out.append({"date": d, "quotes": q, "inst": ins, "meta": {}})
    return out


def prepare(tmp_path, monkeypatch, fetched):
    monkeypatch.chdir(tmp_path)
    snaps = snaps_with_hole()
    for s in snaps:
        store.save(s, 300)
    calls = []

    def twse(run, cfg, d):
        calls.append(d)
        return fetched(snaps, d)
    monkeypatch.setattr(RUN.S, "fetch_inst_twse_by_date", twse)
    monkeypatch.setattr(RUN.S, "fetch_inst_tpex_by_date", lambda *a: (_ for _ in ()).throw(AssertionError("上櫃沒缺，不該抓")))
    return snaps, calls


def test_hole_is_filled_once_and_days_before_first_data_are_left(tmp_path, monkeypatch):
    snaps, calls = prepare(tmp_path, monkeypatch, lambda s, d: {str(1000 + k): {"foreign": 7.0, "trust": k} for k in range(120)})
    d = snaps[3]["date"]
    assert store.inst_missing(snaps[3]) == ["TWSE"] and store.inst_missing(snaps[0]) == ["TWSE", "TPEX"]
    assert RUN.fill_inst_gaps(Run("t"), CFG, "2026-12-30") == [f"{d} TWSE"] and calls == [d]
    got = store.load(d)
    assert store.inst_missing(got) == [] and got["inst"]["5001"] == snaps[3]["inst"]["5001"] and got["quotes"] == snaps[3]["quotes"]
    assert RUN.fill_inst_gaps(Run("t"), CFG, "2026-12-31") == [] and calls == [d]


def test_wrong_day_or_empty_is_not_saved_and_stops_after_five_days(tmp_path, monkeypatch):
    snaps, calls = prepare(tmp_path, monkeypatch, lambda s, d: {c: v for c, v in s[4]["inst"].items() if c < "5"})     # 來源給的是隔天的資料
    for day in range(1, 9):
        for _ in range(2):                                                                                         # 同一天跑兩次只試一次
            assert RUN.fill_inst_gaps(Run("t"), CFG, f"2027-01-0{day}") == []
    assert len(calls) == RUN.GAP_TRIES and store.inst_missing(store.load(snaps[3]["date"])) == ["TWSE"]
    monkeypatch.setattr(RUN.S, "fetch_inst_twse_by_date", lambda *a: {})
    os.remove(RUN.INST_GAPS)
    assert RUN.fill_inst_gaps(Run("t"), CFG, "2027-02-01") == [] and store.inst_missing(store.load(snaps[3]["date"])) == ["TWSE"]


def test_snapshot_with_one_market_missing_is_topped_up(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    s = snaps_with_hole()[3]
    store.save(s, 300)
    asked = []
    monkeypatch.setattr(RUN.S, "fetch_inst", lambda run, cfg, mk, td: asked.append(mk) or {"1000": {"foreign": 1, "trust": 1}})
    RUN.cmd_snapshot(CFG, type("A", (), {"date": s["date"], "force": False})())
    got = store.load(s["date"])["inst"]
    assert asked == ["twse"] and "1000" in got and "5001" in got


def test_selfcheck_names_the_missing_market():
    s = snaps_with_hole()[3]
    now = datetime(2026, 12, 30, 19, 50, tzinfo=SC.TZ)
    text = lambda today, prev: " ".join(m for _, m in SC.evaluate("evening", now, {}, {"snapshot": today, "prev_snapshot": prev}, {})[0])
    full = {**snaps_with_hole()[4], "date": "2026-12-30"}
    assert "缺上市法人資料" in text({**s, "date": "2026-12-30"}, full) and f"{s['date']} 缺上市" in text(full, s)
    assert "法人資料" not in text(full, full) and "法人資料" not in text({**s, "date": "2026-12-30", "meta": {"provisional": True}}, None)


def test_panel_reports_gap_and_span():
    snaps = make({"1111": flat(30)}, inst=lambda c, i: None if i < 5 or i == 12 else (1, 1))
    p = Panel(snaps)
    assert p.inst_gaps() == [f"{p.dates[12]} 上市"] and p.dates[12] in BT.gap_text(p.inst_gaps()) and BT.gap_text([]) == ""
    assert BT.span("2026-04-15", "2026-12-29") == "約 8.5 個月"


def test_streaks_match_replay(world):  # noqa: F811
    snaps, sec = world
    p = Panel(snaps, sec, dict(json.load(open("data/taiex_hist.json"))))
    T, by = p.T - 1, {t: {(s["strategy"], s["code"]) for s in base.scan(p, t)} for t in range(p.T - 12, p.T)}
    got = engine.streaks(p, base.scan(p, T), list(R.PICKERS))
    for s, c in by[T]:
        n = 1
        while n < engine.STREAK and (s, c) in by[T - n]:
            n += 1
        assert got[f"{s}|{c}"] == n
    assert set(got) == {f"{s}|{c}" for s, c in by[T]} and max(got.values()) > 1 or len(got) == 0


def test_growth_waits_for_second_period(world, monkeypatch):  # noqa: F811
    """只有一期營收的訊號留在名單，但模擬倉不買；有兩期的照買。"""
    snaps, sec = world
    now = lambda i: datetime.fromisoformat(snaps[i]["date"] + "T17:00:00").replace(tzinfo=engine.TZ)
    for kind, bought in ((R.GROWTH_ONE, 0), ("營收加速", 1)):
        for f in (engine.ACC, engine.ACC_PREV, engine.LIFE, engine.LIFE_PREV, engine.TRADES):
            if os.path.exists(f):
                os.remove(f)
        for f in os.listdir(engine.SIG_DIR) if os.path.isdir(engine.SIG_DIR) else []:
            os.remove(os.path.join(engine.SIG_DIR, f))
        monkeypatch.setitem(R.FUNCS, "growth", lambda p, c, t, ctx, k=kind: {"kind": k, "level": None, "facts": {}} if c == p.pool(t)[0] else None)
        monkeypatch.setattr(base.score, "rate", lambda *a: {"score": 80, "grade": "B", "full": 100, "parts": {}})
        for i in range(145, 150):
            engine.daily(snaps[i - 129:i + 1], {}, "docs", {}, sec, now=now(i))
        a = json.load(open(engine.ACC))["accounts"]["growth"]
        assert (a["orders"] > 0) == bool(bought)
        assert any(s["strategy"] == "growth" for s in json.load(open("docs/data/strategies.json"))["signals"])


def test_merged_strategy_off_but_records_kept():
    cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
    assert "reversal" not in engine.enabled(cfg) and set(engine.enabled(cfg)) == set(R.NAMES) - {"reversal"}
    assert R.MERGED == {"reversal": "跌深好股"} and "reversal" in AC.GROUP and "reversal" in R.PICKERS


def test_trend_amount_range_is_reachable():
    """1% 風險上限不變；多頭回檔、相對強度設定的上下限都買得到。"""
    cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
    assert cfg["strategy_accounts"]["risk_pct"] == 1.0
    for k in ("pullback", "strength"):
        s = AC.settings(cfg, k)
        for dist in (0.04, 0.06, 0.08, 0.10):
            for sc in (50, 70, 90):
                x = AC.amount_for({"score": sc}, dist, s, 1e6)
                assert s["min"] <= x <= s["max"] and x == AC.amount_for({"score": sc}, dist, {**s, "risk": 1.0}, 1e6)
        assert AC.amount_for({"score": 90}, 0.04, s, 1e6) == s["max"]
