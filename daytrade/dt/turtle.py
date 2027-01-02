"""海龜法則缺口三件套（2027-01-02 使用者拍板補上，只記錄配對）。

1. ATR sizing 配對帳：核心紙上同事件兩本帳，A＝現行固定分倉實際結算，
   B＝海龜式每筆風險拉平（單位風險 1% 權益 ÷ (2×ATR14) 定股數）。
   B 單筆曝險封頂沿用現行分倉上限；股數取整（零股口徑與現行紙上一致，
   現行候選股數亦為整股取整、不以 1 張為最小單位）。缺 ATR14／進場價／
   結算% 的事件不進 B 帳、只計缺漏數，不假設補值。
2. 族群曝險封頂檢查：紙上同日同族群曝險合計對當日開始權益，單族群上限
   25%（暫定參數），超限只標示記錄、不擋單、不改進場。
3. 回撤降倉階梯：只套 B 帳，權益自高點回撤 ≥5% 單位縮 20%（×0.8）、
   ≥10% 再縮 20%（×0.64），以當日開始前權益路徑判定，記錄觸發日數。

不改選股／計分／通知／現行分倉。升級門檻：配對 n≥30 且 B 的 maxDD 與
PF 同時不劣於 A，才建議套用（週檢討判讀）。
"""
from .themes import THEMES

UNIT_RISK_PCT = 1.0      # B 帳單位風險＝權益 1%
ATR_MULT = 2.0           # 海龜停損距離 2×ATR
SECTOR_CAP_PCT = 25.0    # 單族群曝險上限（暫定，% 當日開始權益）
DD_STEPS = ((10.0, 0.64), (5.0, 0.8))   # 回撤% → 單位倍率（由深到淺）
PAIR_MIN_N = 30

_THEME_OF = {}
for _name, _codes in THEMES.items():
    for _c in _codes:
        _THEME_OF.setdefault(_c, _name)


def dd_factor(dd_pct):
    """回撤幅度（正數 %）→ 單位倍率；未達 5% 不縮。"""
    for threshold, factor in DD_STEPS:
        if dd_pct >= threshold:
            return factor
    return 1.0


def b_shares(equity, atr, entry, cap_notional, factor=1.0):
    """B 帳股數：1% 權益 ÷ (2×ATR) 取整，曝險封頂 cap_notional。缺資料回 0。"""
    if not equity or not atr or atr <= 0 or not entry or entry <= 0:
        return 0
    shares = int(equity * UNIT_RISK_PCT / 100 * factor / (ATR_MULT * atr))
    if cap_notional:
        shares = min(shares, int(cap_notional / entry))
    return max(shares, 0)


def _stats(nets, capital):
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x < 0]
    peak, max_dd, eq = capital, 0.0, capital
    for x in nets:
        eq += x
        peak = max(peak, eq)
        max_dd = min(max_dd, (eq - peak) / peak * 100)
    return {"n": len(nets), "net": round(sum(nets)), "equity": round(capital + sum(nets)),
            "retPct": round(sum(nets) / capital * 100, 2),
            "avgPct": round(sum(nets) / len(nets) / capital * 100, 2) if nets else None,
            "winRate": round(len(wins) / len(nets) * 100) if nets else None,
            "pf": round(sum(wins) / -sum(losses), 2) if losses else None,
            "avgWin": round(sum(wins) / len(wins)) if wins else None,
            "avgLoss": round(sum(losses) / len(losses)) if losses else None,
            "maxDD": round(max_dd, 2)}


def _notional(t):
    if t.get("shares") and t.get("entry"):
        return t["shares"] * t["entry"]
    if t.get("pct"):
        return abs(t["net"] / (t["pct"] / 100))
    return 0


def build(trades, picks_by_date, curve, buckets, bucket_of, capital=1_000_000):
    """trades＝核心紙上實際成交逐筆；picks_by_date＝{date:{code:pick}}（含 atr14/sector）；
    curve＝每日 {date,cap}（cap＝當日開始權益）；buckets＝paper.BUCKETS。"""
    day_start = {c["date"]: c.get("cap") or capital for c in curve}
    # --- 1+3. ATR sizing 配對帳（B 含回撤降倉階梯） ---
    a_nets, b_nets, missing = [], [], 0
    b_equity, b_peak, dd_days, dd_triggers = capital, capital, 0, 0
    prev_factor = 1.0
    by_date = {}
    for t in trades:
        by_date.setdefault(t["date"], []).append(t)
    for date in sorted(by_date):
        dd_pct = (b_peak - b_equity) / b_peak * 100 if b_peak else 0
        factor = dd_factor(dd_pct)
        if factor < 1.0:
            dd_days += 1
            if factor < prev_factor:
                dd_triggers += 1
        prev_factor = factor
        day_b = 0
        for t in by_date[date]:
            pk = picks_by_date.get(date, {}).get(t.get("code")) or {}
            atr, entry, pct = pk.get("atr14"), t.get("entry"), t.get("pct")
            if not atr or not entry or pct is None:
                missing += 1
                continue
            cap_pct = buckets[bucket_of(t["kind"])][1]
            shares = b_shares(b_equity, atr, entry, b_equity * cap_pct / 100, factor)
            b_net = round(shares * entry * pct / 100)
            a_nets.append(t["net"])
            b_nets.append(b_net)
            day_b += b_net
        b_equity += day_b
        b_peak = max(b_peak, b_equity)
    a, b = _stats(a_nets, capital), _stats(b_nets, capital)
    ready = bool(a["n"] >= PAIR_MIN_N and b["pf"] is not None and a["pf"] is not None
                 and b["pf"] >= a["pf"] and b["maxDD"] >= a["maxDD"])
    # --- 2. 族群曝險封頂檢查（只標示不擋單） ---
    groups, sector_unknown = {}, 0
    for t in trades:
        pk = picks_by_date.get(t["date"], {}).get(t.get("code")) or {}
        sector = pk.get("sector") or _THEME_OF.get(t.get("code"))
        if not sector:   # 無族群資料不併成一組假超限，另計未知
            sector_unknown += 1
            continue
        g = groups.setdefault((t["date"], sector), {"notional": 0, "net": 0, "n": 0})
        g["notional"] += _notional(t)
        g["net"] += t["net"]
        g["n"] += 1
    over, under = [], []
    for (date, sector), g in sorted(groups.items()):
        base = day_start.get(date) or capital
        pct = g["notional"] / base * 100 if base else 0
        row = {"date": date, "sector": sector, "n": g["n"], "net": round(g["net"]),
               "exposurePct": round(pct, 1)}
        (over if pct > SECTOR_CAP_PCT else under).append(row)
    def _grp(rows):
        return {"groups": len(rows), "n": sum(r["n"] for r in rows),
                "net": sum(r["net"] for r in rows)}
    return {
        "start": "2027-01-02", "pairN": a["n"], "missingAtr": missing,
        "a": a, "b": b, "ready": ready, "pairMinN": PAIR_MIN_N,
        "unitRiskPct": UNIT_RISK_PCT, "atrMult": ATR_MULT,
        "sectorCapPct": SECTOR_CAP_PCT,
        "sectorOver": _grp(over), "sectorUnder": _grp(under),
        "sectorUnknown": sector_unknown,
        "sectorOverRows": over[-10:],
        "ddDays": dd_days, "ddTriggers": dd_triggers,
        "note": "只記錄配對，不改選股/計分/通知/現行分倉；B 缺 ATR 不進帳不補值；"
                "族群超限只標示不擋單；回撤降倉只套 B 帳。",
    }
