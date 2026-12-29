"""九策略共用回測。用法（在 daytrade/ 下）：
  python -m dt.strategies.backtest                       # 用 data/snapshots
  python -m dt.strategies.backtest --snap-dir 別的資料夾   # 例如 history-data 分支補好的較長歷史
輸出 docs/data/strategies_backtest.json 與 docs/strategies_backtest.md。只讀資料，不影響每日更新。

規則：T 日收盤後出訊號、T+1 開盤買；開盤漲停、跳空高過 3%、開盤已破停損都算沒買到。
同一天碰到停損和目標先算停損；跳空跌破停損用開盤價出；整天鎖跌停賣不掉就延到下一天。成本沿用 swingtrack.COST（來回 0.571%）。
同一策略同一檔，前一筆還沒結束不重複進場。
對照組：同一天股票池裡的每一檔都用同樣的進出場規則買，取平均；「贏對照組」＝每筆減掉同一天的平均。
分級（score.py）：A 級跟同策略其他級比、分數高的一半跟低的一半比，差距超過 2 倍標準誤才算有差，兩邊都要 30 筆以上。
主要判準（跑之前就定）：固定抱 10 天的贏對照組幅度；30 筆以上、超過 2 倍標準誤（同一段時間的交易視為一群）、前後兩段同方向才算有差。
"""
import argparse
import json
import math
import os

from .. import store
from ..perf import stats
from ..swingtrack import COST
from . import base, lifecycle, score
from .panel import Panel, mean
from .rules import DESC, MERGED, NAMES, PICKERS

HORIZONS = (5, 10, 20)
MAIN = 10
MIN_N, MIN_CELL = 30, 20
REGIMES = ("多頭趨勢", "盤整", "空頭趨勢")


def entry(b, t, px):
    """T+1 開盤能不能買到：回傳 (進場日序或 None, 沒買到的原因)。"""
    e = t + 1
    if e >= len(b.c):
        return None, "等開盤"
    if b.c[e] is None:
        return None, "停牌"
    if b.locked_up[e]:
        return None, "開盤漲停"
    if b.o[e] > px["entryMax"]:
        return None, "跳空過高"
    if b.o[e] <= px["stop"]:
        return None, "開盤已破停損"
    return e, None


def run_plan(b, e, px):
    """照統一停損／目標／20 天出場。回傳 (狀態, 出場日序, 淨報酬%, 原因)；資料不夠回 open。"""
    en, last = b.o[e], None
    for j in range(e, len(b.c)):
        if b.c[j] is None:
            continue
        last = j
        o, h, lo, c = b.o[j], b.h[j], b.l[j], b.c[j]
        if b.locked_dn[j]:
            continue
        x = None
        if j > e and o <= px["stop"]:
            x = o, "停損（跳空）"
        elif lo <= px["stop"]:
            x = px["stop"], "停損"
        elif j > e and o >= px["target"]:
            x = o, "目標（跳空）"
        elif h >= px["target"]:
            x = px["target"], "目標"
        elif j - e + 1 >= base.MAX_HOLD:
            x = c, "到期"
        if x:
            return "closed", j, (x[0] / en - 1) * 100 - COST, x[1]
    return "open", last, (b.c[last] / en - 1) * 100 - COST, "持有中"


def run_fixed(b, e, h):
    """開盤買、第 h 個交易日收盤賣（那天沒成交或鎖跌停就順延）。資料不夠回 None。"""
    for j in range(e + h - 1, len(b.c)):
        if b.c[j] is not None and not b.locked_dn[j]:
            return (b.c[j] / b.o[e] - 1) * 100 - COST, j
    return None, None


def one(b, t, px):
    e, why = entry(b, t, px)
    if e is None:
        return {"miss": why}
    st, x, net, why = run_plan(b, e, px)
    r = {"e": e, "status": st, "x": x, "plan": net, "why": why}
    for h in HORIZONS:
        r[f"h{h}"], end = run_fixed(b, e, h)
        r["end"] = max(r.get("end") or x, end or x)
    r["est"] = any(b.est[e + 1:r["end"] + 1])
    return r


def control(p, t):
    """第 t 天股票池每一檔都照同樣規則買的平均：{plan, h5, h10, h20, n}。"""
    acc = {k: [] for k in ("plan", *(f"h{h}" for h in HORIZONS))}
    for c in p.pool(t):
        r = one(p.bars[c], t, base.plan(p.bars[c], t))
        if "miss" in r:
            continue
        for k in acc:
            if r[k] is not None and (k != "plan" or r["status"] == "closed"):
                acc[k].append(r[k])
    return {"n": len(p.pool(t)), **{k: mean(v) if v else None for k, v in acc.items()}}


def collect(p, start=None, log=None):
    """跑完整段：回傳 (各策略交易, 對照組, 可測起日)。"""
    start = max(start or 0, 66)
    rows, busy, ctrl, states, first, misses = {k: [] for k in NAMES}, {}, {}, {}, {}, {}
    for t in range(start, p.T - 1):
        if not p.pool(t):
            continue
        ctrl[t] = control(p, t)
        sig = base.scan(p, t)
        hits = {}
        for s in sig:
            hits.setdefault(s["code"], []).append(s["strategy"])
        ev = lifecycle.step(p, states, t, hits)
        cand = [(s["strategy"], s["code"], s["kind"], s["level"], s["score"], s["grade"]) for s in sig] + \
               [("lifecycle", e["code"], e["to"], None, None, None) for e in ev if e["to"]]
        for name, code, kind, level, sc, gr in cand:
            b, key = p.bars[code], (name, code, kind if name == "lifecycle" else None)
            if busy.get(key, -1) >= t:
                continue
            r = one(b, t, base.plan(b, t))
            if "miss" in r:
                misses.setdefault(name, {}).setdefault(r["miss"], 0)
                misses[name][r["miss"]] += 1
                continue
            busy[key] = max(r["x"], t + MAIN)
            first.setdefault(name, t)
            row = {"t": t, "date": p.dates[t], "code": code, "name": b.name, "kind": kind, "regime": p.regime(t), "score": sc, "grade": gr, **r}
            for k in ("plan", *(f"h{h}" for h in HORIZONS)):
                ok = r[k] is not None and ctrl[t][k] is not None and (k != "plan" or r["status"] == "closed")
                row["x_" + k] = r[k] - ctrl[t][k] if ok else None
            if name == "breakout" and level:
                lv = level * b.k[t]
                row["fake"] = any(b.c[j] is not None and b.c[j] < lv for j in range(t + 1, min(p.T, t + 1 + lifecycle.FAKE_DAYS)))
            rows[name].append(row)
        if log and t % 20 == 0:
            log(f"{p.dates[t]} 完成")
    return rows, ctrl, misses


def excess(rows, k, h):
    """贏對照組的平均與標準誤（每 h 個交易日的訊號視為同一群）。"""
    xs = [(r["t"], r["x_" + k]) for r in rows if r.get("x_" + k) is not None]
    if not xs:
        return None, None, 0
    mu, g = mean([x for _, x in xs]), {}
    for t, x in xs:
        a = g.setdefault(t // h, [0.0, 0])
        a[0] += x
        a[1] += 1
    if len(g) < 3:
        return mu, None, len(xs)
    m = len(g)
    se = math.sqrt(m / (m - 1) * sum((s - mu * n) ** 2 for s, n in g.values())) / len(xs)
    return mu, se, len(xs)


def cell(rows, k=f"h{MAIN}"):
    """一格統計：樣本少於 MIN_CELL 只給筆數，標資料不足。"""
    v = [r for r in rows if r.get(k) is not None and r.get("x_" + k) is not None]
    if len(v) < MIN_CELL:
        return {"n": len(v), "ok": False}
    return {"n": len(v), "ok": True, "net": round(mean([r[k] for r in v]), 2), "win": round(sum(r[k] > 0 for r in v) / len(v) * 100),
            "excess": round(mean([r["x_" + k] for r in v]), 2)}


def drawdown(p, rows):
    """資金平均分給當天持有中的每一筆，逐日計算的最大回落 %（重疊的交易不會重複計算；成本算在進場日）。"""
    day = {}
    for r in rows:
        b, last = p.bars[r["code"]], None
        for j in range(r["e"], r["x"] + 1):
            if b.c[j] is None:
                continue
            px = b.o[r["e"]] * (1 + (r["plan"] + COST) / 100) if j == r["x"] else b.c[j]
            day.setdefault(j, []).append(px / (last or b.o[r["e"]]) - 1 - (COST / 100 if last is None else 0))
            last = b.c[j]
    eq = peak = 1.0
    dd = 0.0
    for j in sorted(day):
        eq *= 1 + mean(day[j])
        peak = max(peak, eq)
        dd = min(dd, eq / peak - 1)
    return round(dd * 100, 1) if day else None


def summarize(p, rows, mid):
    """rows：同一策略的交易；mid：前後段分界的日序。"""
    k = f"h{MAIN}"
    done = [r for r in rows if r.get("x_" + k) is not None]
    mu, se, n = excess(done, k, MAIN)
    halves = {"early": cell([r for r in done if r["t"] < mid]), "late": cell([r for r in done if r["t"] >= mid])}
    a, z = (halves[x].get("excess") for x in ("early", "late"))
    if n < MIN_N or se is None:
        verdict = "資料不足"
    elif mu > 2 * se and a is not None and z is not None and a > 0 and z > 0:
        verdict = "贏對照組" if mean([r[k] for r in done]) > 0 else "贏對照組，但扣成本仍虧"
    elif mu > 2 * se:
        verdict = "整體較好，但前後段不一致或資料不足"
    elif mu < -2 * se:
        verdict = "輸對照組"
    else:
        verdict = "看不出差別"
    closed = sorted((r for r in rows if r["status"] == "closed"), key=lambda r: (r["t"], r["code"]))
    ps = stats([{"netPct": r["plan"]} for r in closed])
    px, pse, pn = excess(closed, "plan", base.MAX_HOLD)
    fx = {}
    for h in HORIZONS:
        c = cell(rows, f"h{h}")
        _, s2, _ = excess(rows, f"h{h}", h)
        fx[f"h{h}"] = {**c, "se": round(s2, 2) if s2 is not None and c["ok"] else None}
    return {"n": n, "verdict": verdict, "fixed": fx, "halves": halves,
            "regime": {g: cell([r for r in done if r["regime"] == g]) for g in REGIMES},
            "plan": {**{x: ps[x] for x in ("trades", "winRate", "avg", "avgWin", "avgLoss", "payoff", "pf")},
                     "maxDD": drawdown(p, closed),
                     "hold": round(mean([r["x"] - r["e"] + 1 for r in closed]), 1) if closed else None,
                     "excess": round(px, 2) if px is not None else None, "se": round(pse, 2) if pse is not None else None, "ok": pn >= MIN_N},
            "noEst": cell([r for r in done if not r["est"]]), "open": sum(r["status"] == "open" for r in rows),
            "top5share": top_share(done, k)}


def versus(a, z):
    """兩組「贏對照組」平均的差：{diff, se, verdict}。標準誤把同一段時間的交易視為一群。"""
    k = f"x_h{MAIN}"
    a, z = [r for r in a if r.get(k) is not None], [r for r in z if r.get(k) is not None]
    out = {"na": len(a), "nz": len(z), "diff": None, "se": None, "verdict": "資料不足"}
    if min(len(a), len(z)) < MIN_N:
        return out
    ma, mz, g = mean([r[k] for r in a]), mean([r[k] for r in z]), {}
    for rs, m, sign in ((a, ma, 1), (z, mz, -1)):
        for r in rs:
            g[r["t"] // MAIN] = g.get(r["t"] // MAIN, 0.0) + sign * (r[k] - m) / len(rs)
    if len(g) < 3:
        return out
    se, d = math.sqrt(len(g) / (len(g) - 1) * sum(x * x for x in g.values())), ma - mz
    return {**out, "diff": round(d, 2), "se": round(se, 2), "verdict": "較好" if d > 2 * se else "較差" if d < -2 * se else "看不出差別"}


def by_grade(rows):
    """依策略分級分組。高低半用該策略自己的分數中位數切。"""
    v = [r for r in rows if r.get("score") is not None]
    if not v:
        return None
    mid = sorted(r["score"] for r in v)[len(v) // 2]
    return {"cells": {g: cell([r for r in v if r["grade"] == g]) for g, _ in score.GRADES},
            "count": {g: sum(r["grade"] == g for r in v) for g, _ in score.GRADES},
            "aVsRest": versus([r for r in v if r["grade"] == "A"], [r for r in v if r["grade"] != "A"]),
            "median": mid, "highVsLow": versus([r for r in v if r["score"] >= mid], [r for r in v if r["score"] < mid])}


def top_share(rows, k):
    """最賺 5 筆拿掉後的平均（檢查是不是靠少數幾筆撐起來）。"""
    v = sorted((r[k] for r in rows), reverse=True)
    return round(mean(v[5:]), 2) if len(v) >= MIN_N else None


def advice(name, x):
    """留不留的建議，只由跑之前就定好的判準換算：贏對照組而且扣成本賺錢 → 適合留；輸對照組 → 建議停用；其他都再觀察。決定權在使用者。"""
    if name == "growth":
        return "再觀察", "以前沒有存每期營收和 EPS，還不能回測，先累積資料"
    if name == "lifecycle":
        v = [k["verdict"] for k in x.get("kinds", {}).values()]
        same = v and all(k == "看不出差別" for k in v)
        return "再觀察", "它是追蹤工具，不是選股；" + ("進入任何一個階段後的表現都和對照組看不出差別" if same else "各階段的判讀不一致，見下表")
    f = x["fixed"][f"h{MAIN}"]
    if x["verdict"] == "資料不足":
        return "再觀察", f"只有 {x['n']} 筆，樣本不夠"
    num = f"抱 {MAIN} 天平均比對照組 {f['excess']:+.2f}%，扣成本後每筆 {f['net']:+.2f}%"
    if x["verdict"] == "贏對照組":
        return "適合留", num
    if x["verdict"] == "輸對照組":
        return "建議停用", num
    if x["verdict"].startswith("贏"):
        return "再觀察", num + "：選得比平均好，但還是虧"
    if x["verdict"].startswith("整體較好"):
        return "再觀察", num + "，但前後兩段不一致"
    return "再觀察", num + f"；差距沒有超過誤差範圍（±{2 * f['se']:.2f}%）"


def pooled(rows):
    """所有策略合起來看 A 級有沒有比較好；分數高低半不合併（各策略的分數不能互比）。"""
    x = by_grade([r for k in PICKERS for r in rows[k]])
    return x and {k: x[k] for k in ("cells", "count", "aVsRest")}


def report(p, start=None, log=None):
    rows, ctrl, misses = collect(p, start, log)
    ts = sorted(ctrl)
    out = {}
    for name in NAMES:
        rs = rows[name]
        if name == "growth":
            out[name] = {"n": 0, "verdict": "資料不足", "note": "營收與 EPS 以前只留最新一期，沒有當時公布的數字，不能回測；從現在開始每期存檔"}
            continue
        ds = [r["t"] for r in rs]
        mid = (min(ds) + max(ds)) // 2 if ds else 0      # 該策略可測期間對半切
        out[name] = {**summarize(p, rs, mid), "from": p.dates[min(ds)] if ds else None, "to": p.dates[max(ds)] if ds else None,
                     "mid": p.dates[mid] if ds else None, "miss": misses.get(name, {})}
        if name == "breakout":
            f = [r for r in rs if r.get("fake")]
            out[name]["fake"] = {"n": len(f), "of": len(rs), "fake": cell(f), "held": cell([r for r in rs if not r.get("fake")])}
        if name != "lifecycle":
            out[name]["grades"] = by_grade(rs)
        kinds = sorted({r["kind"] for r in rs})
        if name == "lifecycle":
            kinds = [k for k in lifecycle.STAGES if k in kinds]
        if len(kinds) > 1:
            out[name]["kinds"] = {k: summarize(p, [r for r in rs if r["kind"] == k], mid) for k in kinds}
        if name == "lifecycle":     # 五個階段合在一起沒有意義，只看各階段
            out[name]["verdict"] = "看各階段"
    for name in NAMES:
        out[name]["advice"], out[name]["reason"] = advice(name, out[name])
        if name in MERGED:
            out[name]["advice"], out[name]["reason"] = "已併入", f"併進{MERGED[name]}，不再另外列；以前的回測：{out[name]['reason']}"
    cs = [c for t, c in ctrl.items()]
    avg = lambda k: round(mean([c[k] for c in cs if c[k] is not None]), 2)
    return {"generated": None, "from": p.dates[ts[0]], "to": p.dates[p.T - 1], "span": span(p.dates[ts[0]], p.dates[p.T - 1]), "instGaps": p.inst_gaps(), "days": p.T, "instFrom": next((d for d, s in zip(p.dates, p.snaps) if s.get("inst")), None),
            "cost": COST, "main": MAIN, "minN": MIN_N, "minCell": MIN_CELL, "names": NAMES, "desc": DESC,
            "control": {"stocks": round(mean([c["n"] for c in cs])), "plan": avg("plan"), **{f"h{h}": avg(f"h{h}") for h in HORIZONS}},
            "regimeDays": {g: sum(p.regime(t) == g for t in ts) for g in REGIMES},
            "weights": score.WEIGHTS, "gradeAll": pooled(rows), "strategies": out}, rows


def span(a, z):
    """兩個日期相差多久：「約 8.5 個月」。"""
    from datetime import date
    d = (date.fromisoformat(z) - date.fromisoformat(a)).days
    return f"約 {round(d / 30.4 * 2) / 2:g} 個月"


def gap_text(gaps):
    """法人資料缺口的說明；沒有缺口回空字串。"""
    return "法人資料漏了 " + "、".join(gaps) + "，之後 20 個交易日，法人布局和主力潛伏選不到那個市場的股票。" if gaps else ""


def _c(c, x="excess"):
    return "資料不足（%d）" % c["n"] if not c.get("ok") else f"{c[x]:+.2f}%（{c['n']}）"


def markdown(r):
    s, L = r["strategies"], []
    c = r["control"]
    L += ["# 九策略回測", "",
          f"快照 {r['days']} 天，訊號 {r['from']}～{r['to']}；法人資料 {r['instFrom']} 起。成本來回 {r['cost']}%。",
          f"對照組：同一天股票池平均 {c['stocks']} 檔，用同樣規則買。抱 5／10／20 天平均 {c['h5']:+.2f}%／{c['h10']:+.2f}%／{c['h20']:+.2f}%，照停損目標 {c['plan']:+.2f}%。",
          "盤勢天數：" + "、".join(f"{k} {v}" for k, v in r["regimeDays"].items()) + "。", "",
          "判準在跑之前就定好：抱 10 天、減掉同一天對照組，30 筆以上、超過 2 倍標準誤、前後段同方向才算贏。括號是筆數。", "",
          "## 結論", "", "| 策略 | 判讀 | 筆數 | 每筆淨報酬 | 勝率 | 贏對照組 | 標準誤 |", "|---|---|---:|---:|---:|---:|---:|"]
    def line(name, x):
        f = x.get("fixed", {}).get("h10") or {"ok": False, "n": x["n"]}
        return f"| {name} | {x['verdict']} | {x['n']} | " + (f"{f['net']:+.2f}% | {f['win']}% | {f['excess']:+.2f}% | {f['se'] if f['se'] is not None else '—'} |" if f.get("ok") else "— | — | — | — |")
    flat = [(NAMES[k], s[k]) for k in PICKERS] + [("生命週期：進入" + k, v) for k, v in s["lifecycle"].get("kinds", {}).items()]
    L += [line(n, x) for n, x in flat]
    tested = [(n, x) for n, x in flat if x.get("fixed")]
    L += ["", "## 抱 5／10／20 天，贏對照組", "", "| 策略 | 5 天 | 10 天 | 20 天 | 排除跨除權息推估（10 天） | 拿掉最賺 5 筆後的淨報酬 |", "|---|---:|---:|---:|---:|---:|"]
    L += [f"| {n} | " + " | ".join(_c(x["fixed"][f"h{h}"]) for h in HORIZONS) + f" | {_c(x['noEst'])} | {x['top5share'] if x['top5share'] is not None else '—'} |" for n, x in tested]
    L += ["", "## 照統一停損／目標出場", "", "停損＝2 倍 ATR（4%～10%）、目標＝2 倍停損距離、最多 20 天。最大回撤是資金平均分給持有中的股票、逐日計算的最大回落。", "",
          "| 策略 | 筆數 | 勝率 | 平均賺 | 平均賠 | 盈虧比 | 獲利因子 | 每筆期望值 | 贏對照組 | 最大回撤 | 平均天數 |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for n, x in tested:
        q = x["plan"]
        L.append(f"| {n} | {q['trades']} | " + ("資料不足 |" + " — |" * 8 if not q["ok"] else
                 f"{q['winRate']}% | {q['avgWin']}% | {q['avgLoss']}% | {q['payoff']} | {q['pf']} | {q['avg']:+.2f}% | {q['excess']:+.2f}% | {q['maxDD']}% | {q['hold']} |"))
    L += ["", "## 依盤勢與前後段（抱 10 天，贏對照組）", "", "| 策略 | 多頭趨勢 | 盤整 | 空頭趨勢 | 前段 | 後段 | 分界日 |", "|---|---:|---:|---:|---:|---:|---|"]
    L += [f"| {n} | " + " | ".join(_c(x["regime"][g]) for g in REGIMES) + f" | {_c(x['halves']['early'])} | {_c(x['halves']['late'])} | {x.get('mid') or s['lifecycle']['mid']} |" for n, x in tested]
    if s["breakout"].get("fake"):
        f = s["breakout"]["fake"]
        L += ["", f"箱型突破後 {lifecycle.FAKE_DAYS} 天內跌回箱頂下（假突破）：{f['n']}／{f['of']} 筆，抱 10 天淨報酬 {_c(f['fake'], 'net')}；守住的 {_c(f['held'], 'net')}。這是事後才知道的分組，不能拿來選股。"]
    L += ["", "## 要留哪些（建議）", "", "只用上面跑之前就定好的判準換算：贏對照組而且扣成本賺錢才算「適合留」，輸對照組才「建議停用」。要不要留由使用者決定，開關在 `config.json` 的 `strategies`。", "",
          "| 策略 | 建議 | 原因 |", "|---|---|---|"] + [f"| {NAMES[k]} | {s[k]['advice']} | {s[k]['reason']} |" for k in NAMES]
    gs = [(NAMES[k], s[k]["grades"]) for k in PICKERS if s[k].get("grades")]
    vs = lambda x: x["verdict"] + (f"（{x['na']}：{x['nz']}）" if x["diff"] is None else f" {x['diff']:+.2f}%，標準誤 {x['se']}（{x['na']}：{x['nz']}）")
    L += ["", "## 策略評分分級（抱 10 天，贏對照組）", "",
          "每個策略各自 100 分：A 85 以上、B 75～84、C 65～74、D 未滿 65。跟首頁候選的 A／B／C 分級是兩套。權重還沒驗證，跑這張表之前就定好，跑完沒有調整。", "",
          "| 策略 | A | B | C | D | A 比其他級 | 分數高的一半比低的一半 |", "|---|---:|---:|---:|---:|---|---|"]
    L += [f"| {n} | " + " | ".join(_c(x["cells"][g]) for g in "ABCD") + f" | {vs(x['aVsRest'])} | {vs(x['highVsLow'])} |" for n, x in gs]
    if r["gradeAll"]:
        L.append("| 八個策略合計 | " + " | ".join(_c(r["gradeAll"]["cells"][g]) for g in "ABCD") + f" | {vs(r['gradeAll']['aVsRest'])} | 各策略分數不能互比 |")
    L += ["", "權重：", ""] + [f"- **{NAMES[k]}**：" + "、".join(f"{a} {b}" for a, b in w.items()) for k, w in r["weights"].items()]
    L += ["- **生命週期**：是狀態不是強弱，不評分。"]
    L += ["", "## 沒買到的訊號", ""] + [f"- {NAMES[k]}：" + "、".join(f"{a} {b}" for a, b in sorted(v['miss'].items())) for k, v in s.items() if v.get("miss")]
    L += ["", "## 規則", ""] + [f"- **{NAMES[k]}**：{DESC[k]}。" for k in NAMES]
    L += ["", "## 限制", "",
          f"- 訊號只有{r['span']}（{r['from']} 起），盤勢種類少；同時比較十幾組，光靠運氣也可能有一組看起來有差。各策略起日："
          + "、".join(f"{NAMES[k]} {s[k]['from'][5:].replace('-', '/')}" for k in PICKERS if s[k].get("from")) + "。",
          *(["- " + gap_text(r["instGaps"])] if r["instGaps"] else []),
          "- 除權息日的參考價快照沒有存，用開盤價和當天市場跳空推估，跨到的交易另外列排除後結果。股利所得稅不計。",
          "- 成交量含盤後鉅額的日子（均價落在當天高低點外），量改用前 20 日中位數；均價沒有超出高低點的鉅額認不出來。",
          "- 第一次跑完後改過兩處，都是修錯不是調門檻：潛伏的失敗價原本比進入條件還緊，隔天就會誤判衰退；鉅額交易被當成爆量。改前改後的判讀相同。",
          "- 產業分類用現在的版本；處置、全額交割股沒有歷史名單，沒有排除。已下市的股票在快照裡，仍會計入。",
          "- 評分裡的營收只用現在起存下來的，回測分數不含基本面；法人資料 6 月才有，之前的分數用其他項目換算。",
          f"- 營收獲利成長：{s['growth']['note']}。", ""]
    return "\n".join(L)


def load_panel(snap_dir=None):
    if snap_dir:
        store.SNAP_DIR = snap_dir
    ds = store.dates()
    return Panel([store.load(d) for d in ds], store.load_json(os.path.join("data", "sectors.json"), {}).get("map", {}),
                 dict(store.load_json(os.path.join("data", "taiex_hist.json"), [])),
                 store.load_json(os.path.join("data", "strategies", "ref_prices.json"), {}))


def main(argv=None):
    from datetime import datetime
    from ..debug import TZ
    ap = argparse.ArgumentParser()
    ap.add_argument("--snap-dir")
    ap.add_argument("--out", default="docs")
    ap.add_argument("--rows", help="另存逐筆交易 JSON")
    a = ap.parse_args(argv)
    r, rows = report(load_panel(a.snap_dir), log=print)
    r["generated"] = datetime.now(TZ).strftime("%Y-%m-%d %H:%M")
    with open(os.path.join(a.out, "data", "strategies_backtest.json"), "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(a.out, "strategies_backtest.md"), "w", encoding="utf-8") as f:
        f.write(markdown(r))
    if a.rows:
        with open(a.rows, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)
    print(markdown(r))


if __name__ == "__main__":
    main()
