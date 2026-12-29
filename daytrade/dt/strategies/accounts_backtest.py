"""各策略的買法與本金回測：python -m dt.strategies.accounts_backtest [--snap-dir 資料夾]
輸出 docs/data/strategies_accounts.json 與 docs/strategies_accounts.md。

一、策略成績（主要）：每個買得到的訊號都照該策略的買法做一次，只看百分比，跟有多少錢無關。同一檔前一筆還沒結束不重複算。
  同一批訊號也用統一進出場各做一次，成對比較「買法」有沒有差。
二、模擬倉（次要）：有本金、檔數、手續費低消、成交量上限時會怎樣。
比較項目跑之前就定好（2026-12-29），跑完不挑最好的當結論：區間金額（主要設定）、固定買下限／中間／上限、
  本金 50／100／200／500／1,000／2,000 萬（每檔金額和 1% 風險上限等比例放大）、訊號太多時隨機先買 50 次看運氣。
差別判讀：每 10 天一群算標準誤，兩邊各 30 筆以上、超過 2 倍標準誤才算有差；本金比較另外要差 1 個百分點以上才算有意義。
"""
import argparse
import json
import math
import os
import random

from .. import store
from . import accounts as A, base
from .backtest import MIN_N, gap_text, load_panel, one, span
from .panel import MIN_RUN, mean
from .rules import NAMES, PICKERS

SEEDS, BLOCK, MIN_BLOCKS, MATERIAL = 50, 10, 5, 1.0
SIZES = (0.5, 1, 2, 5, 10, 20)          # 百萬
VARIANTS = (("range", "區間金額", {}), ("min", "固定買下限", {"mode": "min"}), ("mid", "固定買中間", {"mode": "mid"}), ("max", "固定買上限", {"mode": "max"}))
PAIRS = (("range", "mid", "區間金額比固定中間"), ("max", "min", "買上限比買下限"))


def play_of(cfg, name, mode=None, capital=None):
    s = A.settings(cfg, name)
    x = capital / s["capital"] if capital else 1
    return {**s, "mode": mode or s["mode"], "capital": s["capital"] * x, "min": s["min"] * x, "max": s["max"] * x}


def run(p, sig, play, start, rank=None):
    a = A.new(play)
    for t in range(start + 1, p.T):
        A.step(p, a, play, t, sig.get(t - 1, []), rank)
    return a


def _se(groups, mu, n):
    m = len(groups)
    return math.sqrt(m / (m - 1) * sum((s - mu * k) ** 2 for s, k in groups)) / n if m >= 3 else None


def by_signal(p, sig, play):
    """每個訊號一筆：策略自己的買法，和同一批訊號的統一進出場。"""
    rows, busy = [], {}
    for t in sorted(sig):
        for g in sig[t]:
            if busy.get(g["code"], -1) >= t:
                continue
            r = A.per_signal(p, g, t, play)
            if r is None:
                continue
            busy[g["code"]] = r["end"]
            b = p.bars[g["code"]]
            u = one(b, t, {x: g[x] * b.k[t] for x in ("entryMax", "stop", "target")})
            rows.append({"t": t, **r, "uni": u.get("plan")})
    if len(rows) < MIN_N:
        return {"n": len(rows), "ok": False}
    v = [r["pct"] for r in rows]
    w, l = sum(x for x in v if x > 0), -sum(x for x in v if x < 0)
    d = [(r["t"], r["pct"] - r["uni"]) for r in rows if r["uni"] is not None]
    mu, gs, gp = mean([x for _, x in d]), {}, {}
    for t, x in d:
        gs.setdefault(t // BLOCK, []).append(x)
    for r in rows:
        gp.setdefault(r["t"] // BLOCK, []).append(r["pct"])
    se = _se([(sum(x), len(x)) for x in gs.values()], mu, len(d))
    return {"n": len(rows), "ok": True, "open": sum(r["open"] for r in rows), "win": round(sum(x > 0 for x in v) / len(v) * 100), "avg": round(mean(v), 2),
            "se": round(_se([(sum(x), len(x)) for x in gp.values()], mean(v), len(v)) or 0, 2), "pf": round(w / l, 2) if l else None,
            "hold": round(mean([r["end"] - r["t"] for r in rows]), 1), "full": round(sum(r["full"] for r in rows) / len(rows) * 100),
            "uni": round(mean([r["uni"] for r in rows if r["uni"] is not None]), 2), "diff": round(mu, 2), "diffSe": round(se, 2) if se else None,
            "verdict": "資料不足" if not se else "較好" if mu > 2 * se else "較差" if mu < -2 * se else "看不出差別"}


def compare(a, b):
    """a 減 b：{diff（報酬率差，百分點）, se, verdict}。"""
    out = {"diff": None, "se": None, "verdict": "資料不足", "na": len(a["closed"]), "nb": len(b["closed"])}
    r = lambda e, c: [y / x - 1 for x, y in zip([c] + [v[1] for v in e], [v[1] for v in e])]
    d = [(x - y) * 100 for x, y in zip(r(a["equity"], a["capital"]), r(b["equity"], b["capital"]))]
    g = [sum(d[i:i + BLOCK]) for i in range(0, len(d), BLOCK)]
    if min(out["na"], out["nb"]) < MIN_N or len(g) < MIN_BLOCKS:
        return out
    m = mean(g)
    se, tot = math.sqrt(len(g) / (len(g) - 1) * sum((x - m) ** 2 for x in g)), sum(d)
    return {**out, "diff": round(tot, 2), "se": round(se, 2), "verdict": "較好" if tot > 2 * se else "較差" if tot < -2 * se else "看不出差別"}


def size_reading(sizes, pairs):
    """本金跟 100 萬比：往上、往下從哪裡開始變差，主要原因是什麼。"""
    if any(q["verdict"] == "資料不足" for q in pairs.values()):
        return "結束的交易太少，資料不足"
    bad = lambda k: pairs[k]["verdict"] == "較差" and pairs[k]["diff"] <= -MATERIAL
    up, dn = [k for k in ("2", "5", "10", "20") if bad(k)], bad("0.5")
    L = []
    if dn:
        L.append(f"50 萬比 100 萬差 {-pairs['0.5']['diff']:.1f} 個百分點，手續費低消的影響變大")
    if up:
        k, one_ = up[0], sizes["1"]
        x = sizes[k]
        hit = round(x["limited"] / x["orders"] * 100) if x["orders"] else 0
        L.append(f"{int(float(k) * 100):,} 萬開始變差，少 {-pairs[k]['diff']:.1f} 個百分點：{hit}% 的單碰到成交量上限，每次買賣成本從 {one_['costPct']}% 變 {x['costPct']}%")
    return "；".join(L) or "50 萬到 2,000 萬看不出明顯變差"


def report(p, cfg, sig=None):
    if sig is None:
        sig = {t: base.scan(p, t) for t in range(MIN_RUN, p.T)}
    out = {}
    for name in PICKERS:
        mine = {t: [s for s in v if s["strategy"] == name] for t, v in sig.items()}
        days = [t for t, v in sorted(mine.items()) if v]
        play = A.settings(cfg, name)
        rec = {"group": A.GROUP_NAME[play["group"]], "min": play["min"], "max": play["max"], "positions": play["positions"], "stages": play["stages"]}
        if name == "growth" or not days:
            out[name] = {**rec, "signal": {"n": 0, "ok": False}, "note": "以前沒有存每期營收和 EPS，從合併後開始記錄"}
            continue
        start = days[0]
        acc = {k: run(p, mine, play_of(cfg, name, **v), start) for k, _, v in VARIANTS}
        size = {f"{m:g}": run(p, mine, play_of(cfg, name, capital=m * 1e6), start) for m in SIZES}
        rnd = []
        for seed in range(SEEDS):
            r = random.Random(seed)
            rnd.append(A.summary(run(p, mine, play, start, rank=lambda g: r.random()))["ret"])
        rnd.sort()
        main, ix = A.summary(acc["range"]), p.index_ret(p.T - 1, p.T - 1 - start)
        sizes, pairs = {k: A.summary(a) for k, a in size.items()}, {k: compare(a, size["1"]) for k, a in size.items() if k != "1"}
        out[name] = {**rec, "from": p.dates[start], "signals": sum(len(v) for v in mine.values()), "signal": by_signal(p, mine, play),
                     "variants": {k: A.summary(a) for k, a in acc.items()}, "pairs": {f"{a}-{b}": compare(acc[a], acc[b]) for a, b, _ in PAIRS},
                     "sizes": sizes, "sizePairs": pairs, "sizeReading": size_reading(sizes, pairs),
                     "random": {"min": rnd[0], "median": rnd[len(rnd) // 2], "max": rnd[-1], "beat": sum(x < main["ret"] for x in rnd), "of": len(rnd)},
                     "index": round(ix * 100, 2) if ix is not None else None}
    s0 = A.settings(cfg, "breakout")
    first = min(x["from"] for x in out.values() if x.get("from"))
    return {"to": p.dates[-1], "from": first, "span": span(first, p.dates[-1]), "instGaps": p.inst_gaps(), "capital": s0["capital"], "risk": s0["risk"], "minN": MIN_N, "advCap": A.ADV_CAP, "impact": A.IMPACT, "sizes": [f"{m:g}" for m in SIZES],
            "labels": {k: n for k, n, _ in VARIANTS}, "pairLabels": {f"{a}-{b}": n for a, b, n in PAIRS}, "names": NAMES, "strategies": out}


def markdown(r):
    S = [(NAMES[k], r["strategies"][k]) for k in PICKERS]
    T = [(n, x) for n, x in S if x.get("variants")]
    w = lambda v: f"{v / 10000:,g}"
    L = ["# 各策略的買法與本金回測", "", f"截至 {r['to']}。紙上計算，沒有下單。買法、比較項目和假設都在跑之前定好，還沒有驗證；下面不挑最好的當結論。", "",
         "## 策略成績：每個訊號都算，跟本金無關", "",
         "每個買得到的訊號照該策略的買法做一次，只看百分比，扣來回 0.571%。還沒賣掉的照收盤價計。零股也能買，所以有多少錢只影響股數，不影響這張表。", "",
         "| 策略 | 買法 | 筆數（還抱著） | 勝率 | 每筆平均 | 標準誤 | 獲利因子 | 平均天數 | 買滿的比例 | 同一批訊號用統一進出場 | 買法有沒有差 |", "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for n, x in S:
        q = x["signal"]
        L.append(f"| {n} | {x['group']} | " + (f"資料不足（{q['n']}） |" + " — |" * 8 if not q["ok"] else
                 f"{q['n']}（{q['open']}） | {q['win']}% | {q['avg']:+.2f}% | {q['se']} | {q['pf']} | {q['hold']} | {q['full']}% | {q['uni']:+.2f}% | {q['verdict']} {q['diff']:+.2f}%（標準誤 {q['diffSe']}） |"))
    L += ["", "- 慢慢布局：分兩次各買一半，10 個交易日內收盤站上訊號當天以前 10 日最高價才買第二次；停損、2 倍停損距離停利、最多 40 天。",
          "- 順勢進場：一次買足，不設停利，停損跟著最高收盤往上移；箱型突破收盤跌回箱頂下就隔天出。", "- 逆勢搶反彈：一次買足，停損、停利、最多 10 天。", "- 生命週期不買賣。",
          "", "## 模擬倉：本金大小有沒有差", "",
          f"以下才看錢。每檔金額和 1% 風險上限跟著本金放大。假設：每檔最多買 20 日均成交值的 {r['advCap'] * 100:g}%；滑價隨占成交值的比例變大（占 1% 時單邊 0.25%）。格子是報酬，括號是碰到成交量上限的單占幾成。", "",
          "| 策略 | " + " | ".join(f"{int(float(k) * 100):,} 萬" for k in r["sizes"]) + " | 判讀 |", "|---|" + "---:|" * len(r["sizes"]) + "---|"]
    pc = lambda v: f"{v['ret']:+.2f}%（{round(v['limited'] / v['orders'] * 100) if v['orders'] else 0}%）"
    L += [f"| {n} | " + " | ".join(pc(x["sizes"][k]) for k in r["sizes"]) + f" | {x['sizeReading']} |" for n, x in T]
    L += ["", "每次買賣的手續費＋滑價（占金額，不含稅）：", "", "| 策略 | " + " | ".join(f"{int(float(k) * 100):,} 萬" for k in r["sizes"]) + " |", "|---|" + "---:|" * len(r["sizes"])]
    L += [f"| {n} | " + " | ".join(f"{x['sizes'][k]['costPct']}%" for k in r["sizes"]) + " |" for n, x in T]
    L += ["", f"## 模擬倉：每檔買多少（本金 {w(r['capital'])} 萬）", "",
          "| 策略 | 每檔（萬） | 最多檔數 | 起日 | 區間金額報酬 | 同期加權指數 | 最大回落 | 結束／還抱著 | 平均買進 | 資金使用 |", "|---|---:|---:|---|---:|---:|---:|---:|---:|---:|"]
    for n, x in T:
        v = x["variants"]["range"]
        L.append(f"| {n} | {w(x['min'])}～{w(x['max'])} | {x['positions']} | {x['from']} | {v['ret']:+.2f}% | {x['index']:+.2f}% | {v['maxDD']}% | {v['closed']}／{v['open']} | {v['avgCost'] or 0:,} 元 | {v['use']}% |")
    c = lambda q: q["verdict"] + (f"（{q['na']}：{q['nb']} 筆）" if q["diff"] is None else f" {q['diff']:+.2f}（標準誤 {q['se']}）")
    ks = list(r["labels"])
    L += ["", "| 策略 | " + " | ".join(r["labels"][k] for k in ks) + " | " + " | ".join(r["pairLabels"].values()) + " |", "|---|" + "---:|" * len(ks) + "---|" * len(r["pairLabels"])]
    L += [f"| {n} | " + " | ".join(f"{x['variants'][k]['ret']:+.2f}%" for k in ks) + " | " + " | ".join(c(x["pairs"][k]) for k in r["pairLabels"]) + " |" for n, x in T]
    L += ["", "## 模擬倉：挑到哪幾檔的運氣", "", f"檔數有限，訊號太多時只能挑幾檔。同樣買法改成隨機先買，跑 {SEEDS} 次。隨機最差到最好差很多，代表單一報酬數字不能當成策略好壞。", "",
          "| 策略 | 分數高先買 | 其中還沒賣的 | 隨機最差 | 隨機中間 | 隨機最好 | 贏過幾次隨機 |", "|---|---:|---:|---:|---:|---:|---:|"]
    L += [f"| {n} | {x['variants']['range']['ret']:+.2f}% | {x['variants']['range']['openPct']:+.2f}% | {x['random']['min']:+.2f}% | {x['random']['median']:+.2f}% | {x['random']['max']:+.2f}% | {x['random']['beat']}／{x['random']['of']} |" for n, x in T]
    L += ["", "沒買的訊號：", ""] + [f"- {n}：訊號 {x['signals']} 筆；" + "、".join(f"{a} {b}" for a, b in x["variants"]["range"]["skip"].items()) for n, x in T]
    L += ["", "## 限制", "", f"- 訊號只有{r['span']}（{r['from']} 起），抱越久結束的筆數越少；每個策略開始的日子不同，看上面的「起日」。",
          *(["- " + gap_text(r["instGaps"])] if r["instGaps"] else []),
          "- 零股有自己的交易時段和成交價，快照只有整股價格，這裡零股也用整股的開盤價，實際可能買貴一點。",
          "- 成交量上限和滑價係數是假設，沒有用真實成交驗證；停損遇到跳空會超過 1%。", "- 除權息日參考價是推估的，股利視為再投入，不計股利所得稅。", ""]
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--snap-dir")
    ap.add_argument("--out", default="docs")
    a = ap.parse_args(argv)
    r = report(load_panel(a.snap_dir), store.load_json("config.json", {}))
    with open(os.path.join(a.out, "data", "strategies_accounts.json"), "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, separators=(",", ":"))
    md = markdown(r)
    with open(os.path.join(a.out, "strategies_accounts.md"), "w", encoding="utf-8") as f:
        f.write(md)
    print(md)


if __name__ == "__main__":
    main()
