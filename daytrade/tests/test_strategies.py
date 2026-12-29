"""九策略影子：規則正反例、缺資料、未來資料、成交限制、生命週期、存檔與失敗隔離。"""
import copy
import json
import os
import random
from datetime import date, datetime, timedelta

import pytest

from dt import regime
from dt.debug import TZ, Run
from dt.strategies import accounts as AC, accounts_backtest as AB, backtest as BT, base, engine, fundamentals as FD, lifecycle as LC, rules as R, score as SC
from dt.strategies.panel import Panel


@pytest.fixture(autouse=True)
def _clean_regime():
    regime._RET.clear()          # regime.py 依日期快取，假資料不能互相汙染
    yield
    regime._RET.clear()


def days(n, start=date(2026, 1, 5)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def q(code, o, h, l, c, v, pc, market="TWSE", change="auto"):
    return {"code": code, "name": "測" + code, "market": market, "open": o, "high": h, "low": l, "close": c, "volume": v, "value": c * v,
            "change": round(c - pc, 4) if change == "auto" else change, "prev_close": pc}


def flat(n, px=100.0, vol=5e6):
    """每天 (o,h,l,c,v) 完全不動的序列。"""
    return [[px, px * 1.01, px * 0.99, px, vol] for _ in range(n)]


def make(series, inst=None, market="TWSE", ds=None, fill=120):
    """series：{代號: [[o,h,l,c,v] 或 None]}；另外補 fill 檔背景股讓法人資料檔數足夠。inst(code, i) → (外資, 投信) 或 None＝當天沒資料。"""
    n = max(len(s) for s in series.values())
    ds = ds or days(n)
    allq = dict(series)
    for k in range(fill):
        allq[str(8000 + k)] = flat(n, 50.0, 1e4)
    snaps = []
    for i in range(n):
        quotes, ins = {}, {}
        for c, s in allq.items():
            if i >= len(s) or s[i] is None:
                continue
            pc = next((s[j][3] for j in range(i - 1, -1, -1) if s[j]), s[i][3])
            quotes[c] = q(c, *s[i], pc, market)
            x = inst(c, i) if inst else None
            if x is not None:
                ins[c] = {"foreign": x[0], "trust": x[1]}
        snaps.append({"date": ds[i], "quotes": quotes, "inst": ins, "meta": {}})
    return snaps


def hit(name, p, code, t=None, fund=None):
    t = p.T - 1 if t is None else t
    return R.FUNCS[name](p, code, t, R.Ctx(p, t, fund, only=[name]))


# ---------- 各策略：符合、不符合、缺資料 ----------
def quiet_series(n=80):
    """整理：前面振幅大、後面縮小，上漲日量大。"""
    out = []
    for i in range(n):
        w = 0.03 if i < n - 10 else 0.01
        up = i % 2 == 0
        c = 100 * (1.005 if up else 0.997)
        out.append([100, 100 * (1 + w), 100 * (1 - w), c, 8e6 if up else 4e6])
    return out


def test_accumulate():
    s = {"1111": quiet_series()}
    buy, sell = lambda c, i: (1e5, 0), lambda c, i: (-1e5, 0)
    assert hit("accumulate", Panel(make(s, buy)), "1111")["kind"] == "整理＋法人淨買"
    assert hit("accumulate", Panel(make(s, sell)), "1111") is None
    assert hit("accumulate", Panel(make(s)), "1111") is None                                       # 完全沒有法人資料
    assert hit("accumulate", Panel(make(s, lambda c, i: None if i == 70 else (1e5, 0))), "1111") is None   # 中間缺一天也不當成買超
    wide = copy.deepcopy(s)
    for b in wide["1111"][-5:]:
        b[1] = 112
    assert hit("accumulate", Panel(make(wide, buy)), "1111") is None


def trend(n=90, g=0.004, px=100.0, vol=5e6):
    out, c = [], px
    for _ in range(n):
        o, c = c, c * (1 + g)
        out.append([o, c * 1.005, o * 0.995, c, vol])
    return out


def pullback_series():
    s = trend(86, 0.008)
    c = s[-1][3]
    for _ in range(5):          # 量縮拉回到月線附近
        o, c = c, c * 0.991
        s.append([o, o * 1.002, c * 0.998, c, 2e6])
    s.append([c, c * 1.012, c * 0.995, c * 1.01, 2e6])
    return s


def test_pullback():
    s = pullback_series()
    h = hit("pullback", Panel(make({"1111": s})), "1111")
    assert h and h["kind"] == "回測月線"
    red = copy.deepcopy(s)
    red[-1][3] = red[-1][0] * 0.999                       # 沒有收紅
    assert hit("pullback", Panel(make({"1111": red})), "1111") is None
    assert hit("pullback", Panel(make({"1111": trend(92)})), "1111") is None   # 沒有拉回


def breakout_series(tail=None):
    s = flat(80) + [[101, 104, 100.8, 103.8, 1.2e7]]
    return s + (tail or [])


def test_breakout_and_fake():
    assert hit("breakout", Panel(make({"1111": breakout_series()})), "1111")["facts"]["量比"] > 1.5
    low_vol = breakout_series()
    low_vol[-1][4] = 5e6
    assert hit("breakout", Panel(make({"1111": low_vol})), "1111") is None
    gap = breakout_series()
    gap[-1][0] = 104.5
    gap[-1][1] = 106
    gap[-1][2], gap[-1][3] = 104, 105.8
    assert hit("breakout", Panel(make({"1111": gap})), "1111") is None         # 跳空超過 4% 不追
    tail = [[103, 103.5, 99.5, 100, 6e6]] + flat(14)
    rows, _, _ = BT.collect(Panel(make({"1111": breakout_series(tail)})))
    assert [r["fake"] for r in rows["breakout"]] == [True]
    rows, _, _ = BT.collect(Panel(make({"1111": breakout_series(flat(15, 104.0))})))
    assert [r["fake"] for r in rows["breakout"]] == [False]


def test_strength():
    n = 130
    # 目標股每天漲較多、大盤偶爾跌；60 檔背景股成交值夠大才會進排名
    s = {str(2000 + k): trend(n, -0.0002 * (k % 5), 100, 3e6) for k in range(60)}
    s["1111"] = trend(n, 0.004)
    snaps = make(s)
    tai, x = {}, 100.0
    for i, d in enumerate(snaps):
        x *= 1.001 if i % 3 else 0.999
        tai[d["date"]] = x
    p = Panel(snaps, {c: "甲" if c == "1111" else "乙" for c in s}, tai)
    assert hit("strength", p, "1111")["facts"]["強度百分位"] >= 90
    assert hit("strength", p, "2004") is None
    assert hit("strength", Panel(snaps, {}, {}), "1111") is None                 # 沒有大盤資料就不判斷
    assert R.rs_table(p, 110) == {}                                              # 不到 120 天不排名


def test_inst():
    s = {"1111": trend(90, 0.002)}
    buy = lambda c, i: (3e5, 1e5) if c == "1111" else (0, 0)
    assert hit("inst", Panel(make(s, buy)), "1111")["kind"] == "外資投信同買"
    few = lambda c, i: ((4e6, 0) if i in (85, 89) else (0, 0)) if c == "1111" else (0, 0)
    assert hit("inst", Panel(make(s, few)), "1111") is None                      # 只有兩天大買，不算持續
    big = lambda c, i: (3e5, 4e6 if i == 88 else 1e5) if c == "1111" else (0, 0)
    assert hit("inst", Panel(make(s, big)), "1111") is None                      # 投信單日占量八成：疑似被動大單
    assert hit("inst", Panel(make(s)), "1111") is None


def test_inst_other_market_missing_is_not_zero():
    """上市有資料、上櫃整批缺：上櫃要當成缺資料，不是 0。"""
    a = make({"1111": trend(90, 0.002)}, lambda c, i: (1e5, 0))
    p = Panel(a)
    assert p.bars["1111"].inst(p.T - 1, 5) == 5e5
    for s in a:
        s["quotes"]["2222"] = {**s["quotes"]["1111"], "code": "2222", "market": "TPEX"}
    assert Panel(a).bars["2222"].inst(len(a) - 1, 5) is None


def rotation_snaps(amt):
    n = 90
    s, sec = {}, {}
    for k in range(12):
        c = str(1100 + k)
        s[c], sec[c] = trend(n, 0.001, 100, 3e6), "甲"
        s[str(1200 + k)], sec[str(1200 + k)] = flat(n, 100, 3e6), "乙"
    for k in range(12):             # 最後五天甲族群量能放大，前面的股票漲比較多
        for b in s[str(1100 + k)][-5:]:
            b[4] *= amt
        g = 1.03 if k > 5 else 1.001
        for i in range(n - 4, n):
            b, c0 = s[str(1100 + k)][i], s[str(1100 + k)][i - 1][3]
            b[0], b[3] = c0, c0 * g
            b[1], b[2] = b[3] * 1.002, c0 * 0.998
    s["1100"][-1][4] *= 1.2
    return make(s, fill=0), sec


def test_rotation():
    snaps, sec = rotation_snaps(2.0)
    h = hit("rotation", Panel(snaps, sec), "1100")
    assert h and h["facts"]["產業"] == "甲"
    assert hit("rotation", Panel(snaps, sec), "1108") is None       # 族群裡已經漲多的不選
    assert hit("rotation", Panel(snaps, {}), "1100") is None        # 沒有產業分類
    snaps, sec = rotation_snaps(1.0)
    assert hit("rotation", Panel(snaps, sec), "1100") is None       # 量能沒有流入


def test_growth():
    p = Panel(make({"1111": trend(90, 0.001)}))
    f = {"1111": {"ym": "2026-11", "yoy": 30.0, "cyoy": 20.0, "prevYoy": 25.0, "eps": 9.0, "q": 3, "pe": 12.0}}
    assert hit("growth", p, "1111", fund=f)["kind"] == "營收加速"
    for bad in ({"yoy": 15.0, "cyoy": 10.0}, {"cyoy": 35.0}, {"prevYoy": 40.0}, {"eps": None}, {"pe": None}, {"eps": 2.0}):
        assert hit("growth", p, "1111", fund={"1111": {**f["1111"], **bad}}) is None
    assert hit("growth", p, "1111") is None


def test_reversal():
    s = flat(70)
    c = 100.0
    for f in [0.98] * 14 + [0.94] * 3:
        o, c = c, c * f
        s.append([o, o * 1.001, c * 0.995, c, 5e6])
    for k, g in enumerate([1.045] * 6):
        o, c = c, c * g
        s.append([o, max(o, c) * 1.002, o * 0.999, c, (6 + k) * 1e6])
    p = Panel(make({"1111": s}))
    assert any(hit("reversal", p, "1111", t) for t in range(p.T - 6, p.T))
    assert hit("reversal", p, "1111", 86) is None                   # 還在跌
    assert hit("reversal", Panel(make({"1111": flat(95)})), "1111") is None


# ---------- 時間點 ----------
def noisy(n=150, k=40, seed=7):
    rnd, s = random.Random(seed), {}
    for j in range(k):
        px, rows = rnd.uniform(20, 300), []
        drift = rnd.uniform(-0.002, 0.004)
        for _ in range(n):
            o = px * (1 + rnd.gauss(0, 0.006))
            c = o * (1 + rnd.gauss(drift, 0.018))
            rows.append([round(o, 2), round(max(o, c) * (1 + abs(rnd.gauss(0, 0.005))), 2), round(min(o, c) * (1 - abs(rnd.gauss(0, 0.005))), 2),
                         round(c, 2), round(rnd.lognormvariate(0, 0.4) * 3e8 / px)])
            px = c
        s[str(1101 + j)] = rows
    rf = random.Random(seed + 1)
    flow = {(c, i): (rf.gauss(1e5, 4e5), rf.gauss(2e4, 1e5)) for c in s for i in range(n)}
    snaps = make(s, lambda c, i: flow.get((c, i), (0, 0)))
    for c, i, f in (("1105", 100, 0.95), ("1110", 120, 0.5), ("1112", 140, 0.9)):   # 除權息、分割：上市來源漲跌價差是 0
        if i >= n:
            continue
        for t in range(i, n):
            x = snaps[t]["quotes"][c]
            for a in ("open", "high", "low", "close"):
                x[a] = round(x[a] * f, 2)
            x["prev_close"] = snaps[t - 1]["quotes"][c]["close"]
            x["change"] = round(x["close"] - x["prev_close"], 4)
        x = snaps[i]["quotes"][c]
        x["change"], x["prev_close"] = 0.0, x["close"]
    tai, y = {}, 20000.0
    for d in snaps:
        y *= 1 + rf.gauss(0.0005, 0.01)
        tai[d["date"]] = y
    return snaps, {c: "甲乙丙丁"[int(c) % 4] for c in s}, tai


def test_later_days_never_change_earlier_signals():
    snaps, sec, tai = noisy()
    full = Panel(snaps, sec, tai)
    st_full, seen, n = {}, {}, 0
    for t in range(66, full.T):
        ev = LC.step(full, st_full, t)
        seen[t] = (base.scan(full, t), ev, {c: (s["stage"], s["since"], s["dd"]) for c, s in st_full.items()})
        n += len(seen[t][0])
    assert n > 20                                                   # 真的有訊號可以比
    st_cut = {}
    for t in (90, 101, 119, 125, 141, 148):
        cut = Panel(snaps[:t + 1], sec, {d: v for d, v in tai.items() if d <= snaps[t]["date"]})
        assert base.scan(cut, t) == seen[t][0], t
        st_cut = {}
        for i in range(66, t + 1):
            ev = LC.step(cut, st_cut, i)
        assert ev == seen[t][1]
        assert {c: (s["stage"], s["since"], s["dd"]) for c, s in st_cut.items()} == seen[t][2]


def test_ex_dividend_reference():
    s = flat(80)
    for i in range(75, 80):
        s[i] = [95.0, 96, 94.5, 96.0, 5e6]
    for market, change, prev in (("TWSE", 0.0, 96.0), ("TPEX", None, 100.0)):    # 兩個市場的假值都要認得
        snaps = make({"1111": s}, market=market)
        snaps[75]["quotes"]["1111"].update(change=change, prev_close=prev)
        b = Panel(snaps).bars["1111"]
        assert b.est[75] and b.c[74] == pytest.approx(95.0) and b.c[75] == 96.0      # 推估參考價 95，當天漲 1% 有保留
        b = Panel(snaps, refs={snaps[75]["date"]: {"1111": 95.5}}).bars["1111"]
        assert not b.est[75] and b.c[74] == pytest.approx(95.5)


def test_block_trade_is_not_a_volume_breakout():
    s = breakout_series()
    s[-1][4] = 5e6
    snaps = make({"1111": s})
    x = snaps[-1]["quotes"]["1111"]
    x["volume"], x["value"] = 2e8, 2e8 * 108                   # 均價高於當天最高：含盤後鉅額
    p = Panel(snaps)
    assert p.bars["1111"].v[-1] == 5e6 and hit("breakout", p, "1111") is None
    x["value"] = 2e8 * 103                                     # 均價在高低點內就是真的爆量
    assert hit("breakout", Panel(snaps), "1111")


# ---------- 成交與成本 ----------
def px(stop=95.0, target=110.0, mx=103.0):
    return {"stop": stop, "target": target, "entryMax": mx}


def bars(rows):
    return Panel(make({"1111": rows}, fill=0)).bars["1111"]


def test_entry_limits():
    t = 1
    day = lambda o, h, l, c: bars(flat(2) + [[o, h, l, c, 5e6]])
    assert BT.entry(day(101, 102, 100, 101), t, px()) == (2, None)
    assert BT.entry(day(110, 110, 110, 110), t, px(mx=120))[1] == "開盤漲停"
    assert BT.entry(day(104, 105, 103, 104), t, px())[1] == "跳空過高"
    assert BT.entry(day(94, 96, 93, 95), t, px())[1] == "開盤已破停損"
    assert BT.entry(bars(flat(2)), t, px())[1] == "等開盤"
    b = Panel(make({"1111": flat(2) + [None] + flat(1), "2222": flat(4)}, fill=0)).bars["1111"]
    assert BT.entry(b, t, px())[1] == "停牌"


def test_exit_rules():
    run = lambda rows: BT.run_plan(bars(flat(2) + rows), 2, px())
    both = run([[100, 111, 94, 105, 5e6]])
    assert both[3] == "停損" and both[2] == pytest.approx(-5 - BT.COST)                     # 同一天都碰到：先算停損
    gap = run([[100, 101, 99, 100, 5e6], [92, 93, 91, 92, 5e6]])
    assert gap[3] == "停損（跳空）" and gap[2] == pytest.approx(-8 - BT.COST)                # 跳空跌破用開盤價，不是停損價
    lock = run([[100, 101, 99, 100, 5e6], [90, 90, 90, 90, 1e5], [85, 88, 84, 87, 5e6]])
    assert lock[1] == 4 and lock[2] == pytest.approx(-15 - BT.COST)                       # 鎖跌停賣不掉，延到隔天
    assert run([[100, 111, 99, 105, 5e6]])[3] == "目標"
    assert run([[100, 101, 99, 100, 5e6]] * 5)[0] == "open"
    end = run([[100, 101, 99, 100, 5e6]] * 25)
    assert end[0] == "closed" and end[3] == "到期" and end[1] == 2 + base.MAX_HOLD - 1


def test_same_stock_not_reentered_and_small_sample():
    rows = [{"t": i, "h10": 1.0, "x_h10": 1.0, "est": False, "regime": "盤整", "status": "open", "plan": 0, "e": 0, "x": 0, "code": "1"} for i in range(29)]
    assert BT.summarize(None, rows, 10)["verdict"] == "資料不足"
    snaps, sec, tai = noisy()
    got, _, _ = BT.collect(Panel(snaps, sec, tai))
    for name, rs in got.items():
        last = {}
        for r in rs:
            k = (r["code"], r["kind"] if name == "lifecycle" else None)
            assert r["t"] > last.get(k, -1)
            last[k] = max(r["x"], r["t"] + BT.MAIN)


# ---------- 生命週期 ----------
def test_lifecycle_path_and_no_repeat():
    s = flat(70, 108.0) + quiet_series(30) + [[101, 104.5, 100.8, 104.2, 2e7]]
    c = 104.2
    for _ in range(25):
        o, c = c, c * 1.008
        s.append([o, c * 1.003, o * 0.997, c, 7e6])
    for _ in range(30):
        o, c = c, c * 0.985
        s.append([o, o * 1.001, c * 0.997, c, 7e6])
    p, st, seq = Panel(make({"1111": s}, lambda c, i: (1e5, 0))), {}, []
    for t in range(66, p.T):
        seq += [e["to"] for e in LC.step(p, st, t) if e["code"] == "1111"]
    assert seq[:3] == ["潛伏", "發動", "主升"] and "衰退" in seq
    assert all(a != b for a, b in zip(seq, seq[1:]))                                       # 同一階段不重複觸發


def test_lifecycle_fake_breakout():
    b = Panel(make({"1111": breakout_series([[103, 103.2, 99.5, 100, 6e6]])})).bars["1111"]
    new, why, _ = LC.decide(b, 81, "發動", 1, box=101.0, px=103.8)
    assert new == "潛伏" and "假突破" in why


# ---------- 營收、EPS 歷史 ----------
def test_fundamentals_history(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    rev = lambda ym, yoy: [{"code": "1111", "ym": ym, "rev": "1,000,000", "mom": "1", "yoy": yoy, "cyoy": "10"}]
    assert FD.record("revenue", rev("11510", "20"), "2026-11-10") == 1
    assert FD.record("revenue", rev("11510", "20"), "2026-11-11") == 0                     # 沒變不重寫
    FD.record("revenue", rev("11511", "30"), "2026-12-10")
    FD.record("revenue", rev("11511", "28"), "2026-12-20")                                 # 更正：多記一版
    FD.record("eps", [{"code": "1111", "y": "115", "q": "3", "eps": "6.5"}], "2026-11-14")
    assert FD.known("2026-11-09") == {}                                                    # 還沒看到的不能用
    a = FD.known("2026-12-09", {"1111": 15})["1111"]
    assert a["ym"] == "2026-10" and a["yoy"] == 20 and a["prevYoy"] is None and a["q"] == 3 and a["pe"] == 15
    assert FD.known("2026-12-15")["1111"]["yoy"] == 30 and FD.known("2026-12-31")["1111"]["yoy"] == 28
    assert FD.known("2026-12-31")["1111"]["prevYoy"] == 20
    path = os.path.join(FD.DIR, "revenue-2026-11.json")
    with open(path, "w") as f:
        f.write("{壞")
    with pytest.raises(ValueError):                                                        # 壞檔不能被空的蓋掉
        FD.record("revenue", rev("11511", "31"), "2026-12-30")


def test_fetch_extra_records_history_without_changing_output(tmp_path, monkeypatch):
    """extra.py 的接點：多存一份歷史；歷史寫入壞掉時 extra.json 照舊，步驟狀態也一樣。"""
    from dt import extra
    monkeypatch.chdir(tmp_path)
    rows = {"twse_revenue": [{"公司代號": "1111", "資料年月": "11511", "營業收入-當月營收": "1000000", "營業收入-上月比較增減(%)": "1",
                              "營業收入-去年同月增減(%)": "30", "累計營業收入-前期比較增減(%)": "10"}],
            "twse_eps": [{"公司代號": "1111", "年度": "115", "季別": "3", "基本每股盈餘(元)": "6.5"}]}

    def fake(st, cfg, key, **kw):
        if key not in rows:
            raise extra.StepError("沒有")
        return rows[key], "", rows[key]
    monkeypatch.setattr(extra, "fetch_first", fake)
    cfg, outs = {"endpoints": {k: ["x"] for k in rows}}, []
    for broken in (False, True):
        if broken:
            monkeypatch.setattr(FD, "record", lambda *a: 1 / 0)
        run = Run("extra")
        extra.fetch_extra(run, cfg)
        doc = json.load(open("data/extra.json"))
        doc.pop("updated")
        outs.append((doc, [(s.name, s.status) for s in run.steps]))
    assert outs[0] == outs[1] and sorted(os.listdir(FD.DIR)) == ["eps-2026Q3.json", "revenue-2026-11.json"]


# ---------- 評分 ----------
def test_weights_and_grades():
    assert set(SC.WEIGHTS) == set(R.PICKERS) and all(sum(w.values()) == 100 for w in SC.WEIGHTS.values())
    assert [SC.grade(x) for x in (100, 85, 84, 75, 74, 65, 64, 0, None)] == ["A", "A", "B", "B", "C", "C", "D", "D", None]
    assert SC.ramp(5, 0, 10) == 0.5 and SC.ramp(0.05, 0.05, 0) == 0 and SC.ramp(-1, 0.05, 0) == 1 and SC.ramp(None, 0, 1) is None


def test_missing_data_is_completeness_not_points(monkeypatch):
    monkeypatch.setitem(SC.WEIGHTS, "breakout", {"甲": 50, "乙": 30, "丙": 20})
    got = lambda x: (monkeypatch.setattr(SC, "parts", lambda *a: x), SC.rate(None, "1", 0, "breakout", None))[1]
    assert got({"甲": 0.5, "乙": 0.5, "丙": 0.5})["score"] == 50
    r = got({"甲": 0.5, "乙": 0.5, "丙": None})
    assert r["score"] == 50 and r["full"] == 80 and r["parts"]["丙"] is None              # 缺資料不加分也不扣分
    r = got({"甲": 1.0, "乙": None, "丙": None})
    assert r["score"] is None and r["grade"] is None and r["full"] == 50                   # 資料太少不評分


def test_score_uses_growth_only_when_known():
    s = {"1111": quiet_series()}
    p = Panel(make(s, lambda c, i: (1e5, 0)))
    t = p.T - 1
    a = SC.rate(p, "1111", t, "accumulate", R.Ctx(p, t, None, only=["accumulate"]))
    b = SC.rate(p, "1111", t, "accumulate", R.Ctx(p, t, {"1111": {"yoy": 30.0}}, only=["accumulate"]))
    assert a["full"] == 90 and a["parts"]["基本面"] is None and b["full"] == 100 and b["parts"]["基本面"] == 10


def test_every_strategy_scores_and_score_never_filters(monkeypatch):
    snaps, sec, tai = noisy()
    p = Panel(snaps, sec, tai)
    strip = lambda xs: [{k: v for k, v in s.items() if k not in ("score", "grade", "full", "parts")} for s in xs]
    a = [s for t in range(66, p.T) for s in base.scan(p, t)]
    for s in a:
        assert set(s["parts"]) == set(SC.WEIGHTS[s["strategy"]]) and 0 <= s["score"] <= 100 and s["grade"] == SC.grade(s["score"])
    assert len({s["strategy"] for s in a}) >= 5
    monkeypatch.setattr(SC, "rate", lambda *x: 1 / 0)                                       # 評分整個壞掉，訊號一筆都不少
    errs = []
    assert strip(a) == strip([s for t in range(66, p.T) for s in base.scan(p, t, errors=errs)]) and errs


def test_grade_comparison_needs_samples():
    mk = lambda n, x, g, s: [{"t": i, "x_h10": x + (i % 3 - 1) * 0.1, "h10": x, "grade": g, "score": s} for i in range(n)]
    few = BT.by_grade(mk(29, 5, "A", 90) + mk(60, 0, "D", 50))
    assert few["aVsRest"]["verdict"] == "資料不足" and few["count"] == {"A": 29, "B": 0, "C": 0, "D": 60}
    assert BT.by_grade(mk(60, 5, "A", 90) + mk(60, 0, "D", 50))["aVsRest"]["verdict"] == "較好"
    assert BT.by_grade(mk(60, 0, "A", 90) + mk(60, 0, "D", 50))["aVsRest"]["verdict"] == "看不出差別"


def test_advice_follows_fixed_criteria():
    f = {"h10": {"n": 90, "ok": True, "net": 1.0, "excess": 2.0, "se": 0.5}}
    get = lambda v: BT.advice("breakout", {"n": 90, "verdict": v, "fixed": f})[0]
    assert get("贏對照組") == "適合留" and get("輸對照組") == "建議停用"
    assert {get(v) for v in ("看不出差別", "資料不足", "贏對照組，但扣成本仍虧", "整體較好，但前後段不一致或資料不足")} == {"再觀察"}
    assert BT.advice("growth", {})[0] == BT.advice("lifecycle", {})[0] == "再觀察"


# ---------- 模擬倉 ----------
def acct(rows, play, sig=None, first=2, name="breakout", **kw):
    """一檔股票：前 first 天平盤，之後照 rows 走；第 first−1 天收盤後有訊號。"""
    p = Panel(make({"1111": flat(first) + rows}, fill=0))
    g = {"code": "1111", "strategy": name, "close": 100.0, "entryMax": 103.0, "stop": 95.0, "target": 110.0, "level": None, "score": 90, **(sig or {})}
    s = {**AC.settings({}, name), "limit": False, **play}
    a = AC.new(s)
    for t in range(first, p.T):
        AC.step(p, a, s, t, [g] if t == first else [])
    return p, a, s


def test_fee_minimum_and_odd_lots():
    assert AC.fee(1000, 10) == 20 and AC.fee(150_000, 1500) == pytest.approx(85.5 + 42.75)        # 1 張＋500 股：兩張單
    assert AC.fee(105_000, 1050) == pytest.approx(100_000 * 0.000855 + 20)                        # 零股那張不到低消


def test_amount_range_and_risk_cap():
    s = AC.settings({}, "breakout")
    amt = lambda score, dist, **k: AC.amount_for({"score": score}, dist, {**s, **k}, 1_000_000)
    assert amt(90, 0.04) == 200_000 and amt(50, 0.10) == 80_000 and amt(None, 0.04) == pytest.approx(170_000)
    assert amt(90, 0.10) == pytest.approx(100_000)                                                # 區間算出 14 萬，1% 風險上限砍到 10 萬
    assert amt(0, 0.04, mode="max") == 200_000 and amt(99, 0.04, mode="min") == 80_000
    with pytest.raises(ValueError):
        AC.settings({"strategy_accounts": {"breakout": {"min": 5, "max": 1}}}, "breakout")
    assert AC.settings({"strategy_accounts": {"capital": 5e5, "inst": {"positions": 3}}}, "inst")["positions"] == 3


def test_one_share_minimum_so_price_never_drops_a_signal():
    p = Panel(make({"1111": flat(4, 40000.0)}, fill=0))
    s = {**AC.settings({}, "accumulate"), "limit": False}
    a = AC.new(s)
    AC.step(p, a, s, 2, [{"code": "1111", "close": 40000.0, "entryMax": 41200.0, "stop": 38000.0, "target": 44000.0, "score": 60}])
    assert round(a["pos"]["1111"]["units"]) == 1


def test_trailing_stop_and_box_exit():
    up = [[100, 101, 99, 100, 5e6]] + [[100 + 4 * k, 105 + 4 * k, 100 + 4 * k, 104 + 4 * k, 5e6] for k in range(5)]
    _, a, _ = acct(up + [[119, 119, 110, 112, 5e6]], {})
    r = a["closed"][0]
    assert r["why"] == "移動停損" and r["pct"] == pytest.approx(120 * 0.95 - 100 - 0.571, abs=0.1)    # 最高收盤 120，停損跟到 114；110 停利不適用
    _, a, _ = acct([[100, 101, 99, 100, 5e6], [100, 100, 97, 98, 5e6], [97, 98, 96, 97, 5e6]], {}, {"level": 99.0})
    assert a["closed"][0]["why"] == "跌回箱內" and a["closed"][0]["pct"] == pytest.approx(-3 - 0.571, abs=0.05)   # 收盤跌回，隔天開盤出


def test_second_buy_needs_confirmation_known_before_open():
    base_ = [[100, 100.9, 99.5, 100, 5e6]] * 3
    p, a, _ = acct(base_ + [[100, 103, 100, 102.5, 5e6], [102.6, 103, 102, 102.8, 5e6]], {}, name="accumulate")
    s = a["pos"]["1111"]
    assert s["stage"] == 2 and 100 < s["en"] < 102.6                                             # 確認那天收盤之後，隔天開盤才買
    _, a, _ = acct(base_ + [[100, 103, 100, 102.5, 5e6]], {}, name="accumulate")
    assert a["pos"]["1111"]["stage"] == 1                                                        # 當天還沒買
    _, a, _ = acct([[100, 100.9, 99.5, 100, 5e6]] * 14, {}, name="accumulate")
    assert a["pos"]["1111"].get("single") and a["pos"]["1111"]["half"] == 0                      # 逾期不補
    loss = lambda s: s["units"] * (s["en"] - s["stop"])
    assert loss(s) <= 10_000 * 1.01                                                               # 兩筆合計仍在 1% 內


def test_counter_time_exit_and_no_buy_when_locked():
    _, a, _ = acct([[100, 101, 99, 100, 5e6]] * 12, {}, name="reversal")
    assert a["closed"][0]["why"] == "到期" and a["equity"][-1][2] == 0
    _, a, _ = acct([[110, 110, 110, 110, 5e6]], {}, {"entryMax": 120.0})
    assert a["skip"]["沒買到"] == 1 and a["cash"] == 1_000_000


def test_room_cash_and_priority():
    s = {str(1101 + k): flat(6) for k in range(8)}
    p = Panel(make(s, fill=0))
    play = {**AC.settings({}, "breakout"), "limit": False, "positions": 3}
    g = [{"code": c, "close": 100.0, "entryMax": 103.0, "stop": 95.0, "target": 110.0, "score": sc} for c, sc in zip(s, (50, 90, None, 70, 70, 60, 55, 52))]
    a = AC.new(play)
    AC.step(p, a, play, 2, g)
    assert set(a["pos"]) == {"1102", "1104", "1105"} and a["skip"]["檔數已滿"] == 5                # 分數高先買，同分看成交值、代號
    AC.step(p, a, play, 3, g)
    assert a["skip"]["已經持有"] == 3 and len(a["pos"]) == 3
    big = {**play, "positions": 8, "min": 300_000, "max": 300_000, "risk": 1}
    a = AC.new(big)
    AC.step(p, a, big, 2, g)
    assert a["cash"] >= 0 and a["skip"]["現金不夠"] >= 4


def test_turnover_limit_and_rising_cost():
    p = Panel(make({"1111": flat(30)}, fill=0))                                                  # 日均成交值 5 億
    b, play = p.bars["1111"], {"limit": True}
    assert AC.adv(b, 25) == 5e8 and AC.slip(b, 25, 1e4, play) == 0.0005
    assert AC.slip(b, 25, 5e6, play) == pytest.approx(0.0025) and AC.slip(b, 25, 5e6, {}) == 0.0005
    s = {**AC.settings({}, "breakout"), "capital": 1e8, "min": 8e6, "max": 2e7}
    a = AC.new(s)
    AC.step(p, a, s, 25, [{"code": "1111", "close": 100.0, "entryMax": 103.0, "stop": 95.0, "target": 110.0, "score": 90}])
    assert a["limited"] == 1 and a["pos"]["1111"]["cost"] == pytest.approx(5e6, rel=0.01)


def test_win_rate_does_not_depend_on_money():
    """策略成績：本金、檔數、每檔金額怎麼改，每個訊號的百分比都一樣。"""
    snaps, sec, tai = noisy()
    p = Panel(snaps, sec, tai)
    sig = [(t, s) for t in range(66, p.T) for s in base.scan(p, t)]
    seen = {}
    for t, s in sig[::7]:
        r = [AC.per_signal(p, s, t, {**AC.settings({}, s["strategy"]), **k}) for k in ({}, {"capital": 1e4, "min": 1, "max": 2, "positions": 1}, {"capital": 1e10, "min": 1e8, "max": 1e9})]
        assert r[0] == r[1] == r[2]
        seen[s["strategy"]] = 1
    assert len(seen) >= 4


def test_accounts_never_use_later_days():
    snaps, sec, tai = noisy()
    full = Panel(snaps, sec, tai)
    sig = {t: base.scan(full, t) for t in range(66, 150)}
    cut = Panel(snaps[:131], sec, tai)
    for name in AC.GROUP:
        mine = {t: [s for s in v if s["strategy"] == name] for t, v in sig.items()}
        s = AC.settings({}, name)
        a, b = AB.run(full, mine, s, 66), AB.run(cut, mine, s, 66)
        assert [x[:2] for x in a["equity"][:len(b["equity"])]] == [[d, pytest.approx(v, abs=0.05)] for d, v, _ in b["equity"]]
        assert a["closed"][:len(b["closed"])] == b["closed"]
        for d, eq, val in a["equity"]:
            assert eq > 0 and val <= eq * 1.0001                                                  # 不會借錢買


# ---------- 每日紀錄 ----------
def run_daily(snaps, sec, day_time):
    return engine.daily(snaps, {}, "docs", {}, sec, now=datetime.fromisoformat(day_time).replace(tzinfo=TZ))


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    snaps, sec, tai = noisy()
    os.makedirs("data")
    with open("data/taiex_hist.json", "w") as f:
        json.dump(sorted(tai.items()), f)
    return snaps, sec


def test_daily_rerun_same_and_frozen_after_open(world):
    snaps, sec = world
    for i in range(140, 150):
        run_daily(snaps[i - 129:i + 1], sec, snaps[i]["date"] + "T17:00:00")
    d = snaps[149]["date"]
    f = os.path.join(engine.SIG_DIR, d + ".json")
    read = lambda x: open(x, encoding="utf-8").read()
    life, sig = read(engine.LIFE), json.loads(read(f))
    run_daily(snaps[20:150], sec, d + "T21:40:00")                                          # 同一天重跑
    assert read(engine.LIFE) == life and json.loads(read(f))["signals"] == sig["signals"]
    before = read(f)
    run_daily(snaps[20:150], sec, "2026-12-31T10:00:00")                                    # 下一個交易日開盤後不再改
    assert read(f) == before
    out = json.loads(read("docs/data/strategies.json"))
    assert out["date"] == d and set(out["track"]["stats"]) == set(R.PICKERS)


def test_daily_matches_full_history_and_keeps_trades(world):
    """每天只看 130 天，訊號要跟整段歷史算的一樣；已結束的交易不會被改。"""
    snaps, sec = world
    full = Panel(snaps, sec, dict(json.load(open("data/taiex_hist.json"))))
    old = {}
    for i in range(130, 150):
        run_daily(snaps[i - 129:i + 1], sec, snaps[i]["date"] + "T17:00:00")
        got = json.load(open(os.path.join(engine.SIG_DIR, snaps[i]["date"] + ".json")))["signals"]
        assert [{k: v for k, v in s.items() if k != "aux"} for s in got] == json.loads(json.dumps(base.scan(full, i)))
        now = json.load(open(engine.TRADES)) if os.path.exists(engine.TRADES) else {}
        assert all(now.get(k) == v for k, v in old.items())
        old = now
    assert old


def test_switch_off_one_keeps_others_and_records(world):
    snaps, sec = world
    run = lambda i, sw: engine.daily(snaps[i - 129:i + 1], {"strategies": sw}, "docs", {}, sec, now=datetime.fromisoformat(snaps[i]["date"] + "T17:00:00").replace(tzinfo=TZ))
    sig = lambda i: json.load(open(os.path.join(engine.SIG_DIR, snaps[i]["date"] + ".json")))["signals"]
    for i in range(130, 145):
        run(i, {})
    base_sig, life = sig(144), open(engine.LIFE).read()
    off = base_sig[0]["strategy"]
    done = json.load(open(engine.TRADES))
    run(144, {off: False, "lifecycle": False})
    assert sig(144) == [s for s in base_sig if s["strategy"] != off]                        # 其他策略一筆不差
    assert open(engine.LIFE).read() == life and sig(140) and json.load(open(engine.TRADES)) == done
    for i in range(145, 150):
        run(i, {off: False, "lifecycle": False})
    now = json.load(open(engine.TRADES))
    assert all(now[k] == v for k, v in done.items())                                        # 舊紀錄都在
    assert open(engine.LIFE).read() == life
    run(149, {})                                                                            # 再打開：中間幾天補推回來
    assert json.load(open(engine.LIFE))["date"] == snaps[149]["date"]
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config.json"), encoding="utf-8"))
    assert cfg["strategies"] == {k: k not in R.MERGED for k in R.NAMES}          # 併入別的名單的才關


def test_daily_accounts_match_replay_and_rerun(world):
    """每天存檔、讀檔往前推，要跟一次跑完一樣；同一天重跑不會重複買。"""
    snaps, sec = world
    cfg = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config.json"), encoding="utf-8"))
    cfg["strategies"] = {}                       # 全部打開，才能跟一次跑完的比
    day = lambda i, h: engine.daily(snaps[i - 129:i + 1], cfg, "docs", {}, sec, now=datetime.fromisoformat(snaps[i]["date"] + h).replace(tzinfo=TZ))
    for i in range(130, 150):
        day(i, "T17:00:00")
        one = open(engine.ACC).read()
        day(i, "T21:40:00")
        assert open(engine.ACC).read() == one
    p = Panel(snaps, sec, dict(json.load(open("data/taiex_hist.json"))))
    sig = {t: base.scan(p, t) for t in range(130, 150)}
    got, traded = json.load(open(engine.ACC))["accounts"], 0
    for name in AC.GROUP:
        a = AB.run(p, {t: [s for s in v if s["strategy"] == name] for t, v in sig.items()}, AC.settings(cfg, name), 130)
        assert got[name]["equity"][-1][1] == pytest.approx(a["equity"][-1][1], abs=2) and set(got[name]["pos"]) == set(a["pos"])
        assert [(r["code"], r["in"], r["out"], r["why"]) for r in got[name]["closed"]] == [(r["code"], r["in"], r["out"], r["why"]) for r in a["closed"]]
        traded += len(a["closed"]) + len(a["pos"])
    assert traded > 5


def test_account_failure_keeps_signals(world, monkeypatch):
    snaps, sec = world
    monkeypatch.setattr(AC, "advance", lambda *a: 1 / 0)
    msg = run_daily(snaps[:140], sec, snaps[139]["date"] + "T17:00:00")
    out = json.load(open("docs/data/strategies.json"))
    assert "模擬倉略過" in msg and out["signals"] is not None and "error" in out["accounts"] and os.path.exists(engine.LIFE)


def test_late_run_is_marked_and_not_tracked(world):
    snaps, sec = world
    run_daily(snaps[10:140], sec, "2026-12-31T10:00:00")
    assert json.load(open(os.path.join(engine.SIG_DIR, snaps[139]["date"] + ".json")))["late"] is True
    run_daily(snaps[20:150], sec, snaps[149]["date"] + "T17:00:00")
    assert not os.path.exists(engine.TRADES) and json.load(open("docs/data/strategies.json"))["track"]["live"] == []


def test_corrupt_record_is_not_overwritten(world):
    snaps, sec = world
    run_daily(snaps[:140], sec, snaps[139]["date"] + "T17:00:00")
    with open(engine.LIFE, "w") as f:
        f.write("{壞")
    with pytest.raises(ValueError):
        run_daily(snaps[11:141], sec, snaps[140]["date"] + "T17:00:00")
    assert open(engine.LIFE).read() == "{壞"


def test_provisional_reference_price_recorded(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    snaps = make({"1111": flat(3)}, fill=0)
    snaps[-1]["meta"] = {"provisional": True}
    snaps[-1]["quotes"]["1111"]["prev_close"] = 97.0
    assert engine.record_refs(snaps) == {snaps[-1]["date"]: {"1111": 97.0}}
    snaps[-1]["meta"], snaps[-1]["quotes"]["1111"]["prev_close"] = {}, 100.0                # 官方資料覆蓋後仍保留
    assert engine.record_refs(snaps)[snaps[-1]["date"]] == {"1111": 97.0}


def test_failure_does_not_touch_existing_update(world, monkeypatch):
    """新程式整個壞掉：網站照樣更新，步驟狀態不變（不會多發通知），既有輸出一樣。"""
    from dt import store, web
    snaps, sec = world
    for s in snaps[-70:]:
        store.save(s, 200)
    with open("data/sectors.json", "w") as f:
        json.dump({"map": sec}, f)
    monkeypatch.setattr(web.orders, "load", lambda: {})
    calls, outs = [], []

    def boom(*a, **k):
        calls.append(1)
        raise RuntimeError("壞了")
    real = engine.daily
    for fn in (real, boom):
        monkeypatch.setattr(engine, "daily", fn)
        os.makedirs("docs/data", exist_ok=True)
        run = Run("web")
        web.build_web(run, {"criteria": {}, "price": {}}, "docs")
        docs = {}
        for name in ("market.json", "stocks.json", "perf.json", "signals.json"):
            d = json.load(open(os.path.join("docs", "data", name)))
            docs[name] = {k: v for k, v in d.items() if k not in ("updated", "generatedAt")}
        outs.append((run.steps[-1].status, run.steps[-1].warnings, [s.name for s in run.problems()], docs))
    assert calls and outs[0] == outs[1]
    assert "略過" in run.steps[-1].infos["九策略影子"]


def test_one_strategy_error_keeps_others(monkeypatch):
    snaps, sec, tai = noisy(n=100)
    p, errs = Panel(snaps, sec, tai), []
    monkeypatch.setitem(R.FUNCS, "pullback", lambda *a: 1 / 0)
    got = [s for t in range(70, 100) for s in base.scan(p, t, errors=errs)]
    assert errs and got and all(s["strategy"] != "pullback" for s in got)
    with pytest.raises(ZeroDivisionError):      # 回測不吞錯
        base.scan(p, 99)


def test_page_reads_only_new_files():
    docs = os.path.join(os.path.dirname(__file__), "..", "docs")
    page = open(os.path.join(docs, "strategies.html"), encoding="utf-8").read()
    assert "只記錄，不影響候選與通知" in page and "noindex" in page
    bt = json.load(open(os.path.join(docs, "data", "strategies_backtest.json"), encoding="utf-8"))
    assert set(bt["names"]) == set(R.NAMES) and bt["strategies"]["growth"]["verdict"] == "資料不足"
