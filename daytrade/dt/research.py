"""影子研究（2026-12-24 使用者追加）：Day-type／ORB 回測／VWAP 回踩／盤中 RS；
2026-12-26 使用者拍板追加斐波回踩（5 分 K BOS＋回踩 0.7–0.79 區）。
2026-12-27 使用者拍板追加 ETF 被動買賣盤推估影子（見 etf_passive）。
2026-12-28 使用者核准追加蒙地卡羅重播影子（見 mc_replay）。
2026-12-29 使用者拍板追加跌深反彈短打影子 A/B/C（見 rebound_shadow）。
2026-12-30 使用者拍板追加 TTM Squeeze 波動壓縮突破影子 A/B/C（見 squeeze_shadow）。
全部影子記錄統計，不改選股、不推播、不佔分倉；用既有 1 分 K 存檔（data/minutes）回推，
取樣稀疏（約每分鐘一輪全市場掃描），結果只看方向、累積 20 個交易日再議。
"""
import glob
import gzip
import json
import os

COST = 0.35   # 當沖來回成本假設 %（與盤中訊號口徑一致）


def _px(b):
    return b[4] if len(b) >= 6 else b[1]


def _vol(b):
    return b[5] if len(b) >= 6 else (b[2] if len(b) >= 3 else None)


def _clean(bars):
    out = []
    for b in bars or []:
        if b and len(b) >= 2 and _px(b):
            out.append((str(b[0]), _px(b), _vol(b)))
    return sorted(out)


def day_type(idx_chg, up_ratio, avg_chg):
    """Day-type 分類（影子）：指數漲跌＋市場廣度。趨勢日順勢、震盪日反轉、分歧日減量。"""
    if idx_chg is None:
        return None
    if idx_chg >= 1 and (up_ratio or 0) >= 0.6:
        return "趨勢多"
    if idx_chg <= -1 and (up_ratio or 1) <= 0.4:
        return "趨勢空"
    if abs(idx_chg) < 0.5:
        return "震盪"
    if avg_chg is not None and (idx_chg > 0) != (avg_chg > 0):
        return "分歧"
    return "趨勢多" if idx_chg > 0 else "趨勢空"


def orb_trade(bars, or_end="0915"):
    """ORB 影子：開盤區間（09:00–09:15）高點突破進場、區間低點停損、收盤出。回傳報酬%或 None。"""
    rows = _clean(bars)
    or_rows = [r for r in rows if r[0] <= or_end]
    rest = [r for r in rows if r[0] > or_end]
    if len(or_rows) < 2 or not rest:
        return None
    hi, lo = max(r[1] for r in or_rows), min(r[1] for r in or_rows)
    if hi <= lo:
        return None
    for k, (_, px, _) in enumerate(rest):
        if px > hi:   # 突破進場（取樣價）
            exit_px = rest[-1][1]
            for _, p2, _ in rest[k + 1:]:   # 只看進場之後（2026-12-30：以前連進場前跌破的也算停損）
                if p2 < lo:
                    exit_px = lo
                    break
            return round((exit_px / px - 1) * 100 - COST, 2)
    return None


def vwap_pullback_trade(bars):
    """VWAP 回踩影子：站上 VWAP 後回踩不破（±0.3%）再上彎進場、收盤出。回傳報酬%或 None。"""
    rows = _clean(bars)
    if len(rows) < 10:
        return None
    pv = vv = 0.0
    prev_vol = 0
    above = False
    entry = None
    for t, px, vol in rows:
        if vol and vol > prev_vol:
            pv += (vol - prev_vol) * px
            vv += vol - prev_vol
            prev_vol = vol
        if not vv:
            continue
        vwap = pv / vv
        if px > vwap * 1.005:
            above = True
        elif above and entry is None and vwap * 0.997 <= px <= vwap * 1.003 and t >= "0930":
            entry = px   # 回踩 VWAP 不破
        elif entry is not None and px < vwap * 0.99:
            return round((px / entry - 1) * 100 - COST, 2)   # 跌破出場
    if entry is None:
        return None
    return round((rows[-1][1] / entry - 1) * 100 - COST, 2)


def _buckets5(rows):
    """取樣價聚合成 5 分 K：[(bucket_start_min, high, low, close)]。"""
    out = {}
    for t, px, _ in rows:
        try:
            mins = int(t[:2]) * 60 + int(t[2:4])
        except (ValueError, IndexError):
            continue
        k = mins // 5
        b = out.get(k)
        if b is None:
            out[k] = [px, px, px]
        else:
            b[0] = max(b[0], px)
            b[1] = min(b[1], px)
            b[2] = px
    return [(k * 5, v[0], v[1], v[2]) for k, v in sorted(out.items())]


def fib_pullback_trade(bars):
    """斐波回踩影子（2026-12-26）：5 分 K 收盤 BOS 突破波段高點後，
    價格回踩斐波 0.7–0.79 深回撤區（波段低點＋0.21~0.30×波段幅度）進場，
    停損波段低點下、目標突破後新高、收盤強制出。回傳報酬%或 None。
    只記錄統計，不改選股、不推播。"""
    rows = _clean(bars)
    bk = _buckets5(rows)
    if len(bk) < 6:
        return None
    # 找第一個 BOS：收盤站上先前波段高點（至少 2 根在前）
    bos = None
    for i in range(2, len(bk)):
        prior_hi = max(b[1] for b in bk[:i])
        if bk[i][3] > prior_hi:
            bos = i
            swing_lo = min(b[2] for b in bk[:i])
            break
    if bos is None:
        return None
    peak = max(b[1] for b in bk[:bos + 1])
    if peak <= swing_lo or (peak - swing_lo) / peak < 0.005:
        return None   # 波段幅度太小，雜訊不計
    entry = None
    for _, hi, lo, close in bk[bos + 1:]:
        if entry is None:
            if lo < swing_lo:
                return None   # 回踩前先破波段低點，結構作廢
            peak = max(peak, hi)
            rng = peak - swing_lo
            zone_lo, zone_hi = swing_lo + 0.21 * rng, swing_lo + 0.30 * rng
            if zone_lo <= close <= zone_hi:
                entry = close
            continue
        if lo < swing_lo:
            return round((swing_lo / entry - 1) * 100 - COST, 2)   # 停損
        if hi >= peak:
            return round((peak / entry - 1) * 100 - COST, 2)       # 到前高止盈
    if entry is None:
        return None
    return round((bk[-1][3] / entry - 1) * 100 - COST, 2)          # 收盤強制出


def rs_forward(bars, prev_close, idx_chg, at="1100"):
    """盤中 RS 影子：at 時點個股漲幅−指數當日漲幅（近似）分組，看 at→收盤報酬。回傳 (rs, fwd%) 或 None。"""
    rows = _clean(bars)
    if not rows or not prev_close or idx_chg is None:
        return None
    mid = [r for r in rows if r[0] <= at]
    if not mid or rows[-1][0] <= at:
        return None
    px_at = mid[-1][1]
    rs = round((px_at / prev_close - 1) * 100 - idx_chg, 2)
    fwd = round((rows[-1][1] / px_at - 1) * 100 - COST, 2)
    return rs, fwd


def _agg(rets):
    rets = [r for r in rets if r is not None]
    if not rets:
        return {"n": 0, "avgPct": None, "winRate": None}
    return {"n": len(rets), "avgPct": round(sum(rets) / len(rets), 2),
            "winRate": round(sum(r > 0 for r in rets) / len(rets) * 100)}


# ---------- ETF 被動買賣盤推估影子（2026-12-27 使用者拍板） ----------
# 概念：ETF 成分股調整（換股）與申購贖回會在成分股留下規模遠大於主動投信的
# 投信買賣超。現有資料源有每日個股投信買賣超（快照 inst）與成交值，但沒有
# 各投信每日 ETF 持股/申贖清單的穩定免費官方 API（各投信官網格式不一），
# 因此本影子以「投信買賣超金額佔當日成交值比例＋金額門檻」推估被動盤事件，
# ETF 成分調整清單本身標示資料不足、不補假值。只記錄對照後續報酬，
# 不改選股/計分/推播/分倉；2026-12-28 起前向記錄（不回推歷史灌樣本），
# 累積 20 個交易日且事件 n>=30 才評估是否升級。
ETF_START = "2026-12-28"
ETF_RATIO_MIN = 15.0        # 投信買賣超金額 / 當日成交值 %
ETF_AMT_MIN = 3e8           # 投信買賣超金額下限（元），排除小額主動投信
ETF_DEDUP_DAYS = 5          # 同股同向 5 個交易日內只計一次（換股波段去重）


def _etf_day_rows(snap):
    """單日被動盤推估列：[{code,name,amt(億),ratio%}]，依金額絕對值排序。"""
    quotes, inst = snap.get("quotes") or {}, snap.get("inst") or {}
    rows = []
    for code, q in quotes.items():
        if len(code) != 4 or not code.isdigit() or code.startswith("00"):
            continue
        trust = (inst.get(code) or {}).get("trust")
        close, value = q.get("close"), q.get("value")
        if not trust or not close or not value:
            continue
        amt = trust * close
        ratio = amt / value * 100
        if abs(ratio) >= ETF_RATIO_MIN and abs(amt) >= ETF_AMT_MIN:
            rows.append({"code": code, "name": q.get("name") or "",
                         "amt": round(amt / 1e8, 1), "ratio": round(ratio, 1)})
    return sorted(rows, key=lambda r: -abs(r["amt"]))


def etf_passive(snaps):
    """ETF 被動買賣盤影子彙總：最新日推估名單＋前向事件後續報酬對照。

    事件＝ETF_START 後被動盤規模投信買/賣超（去重後），以事件日收盤為基準
    對照 +1/+5/+20 交易日報酬（未扣成本，賣盤組負值代表續跌）。
    """
    snaps = [s for s in (snaps or []) if s.get("inst") and s.get("quotes")]
    snaps = sorted(snaps, key=lambda s: s.get("date") or "")
    if not snaps:
        return {"date": None, "days": 0, "events": 0, "topBuy": [], "topSell": [],
                "buy": {}, "sell": {}, "start": ETF_START}
    latest = snaps[-1]
    rows = _etf_day_rows(latest)
    closes = [{c: q.get("close") for c, q in (s.get("quotes") or {}).items()}
              for s in snaps]
    seen, events = {}, []
    for i, snap in enumerate(snaps):
        if (snap.get("date") or "") < ETF_START:
            continue
        for r in _etf_day_rows(snap):
            side = "buy" if r["amt"] > 0 else "sell"
            key = (r["code"], side)
            if key in seen and i - seen[key] <= ETF_DEDUP_DAYS:
                continue
            seen[key] = i
            base = closes[i].get(r["code"])
            fwd = {}
            for n in (1, 5, 20):
                px = closes[i + n].get(r["code"]) if i + n < len(snaps) else None
                fwd[n] = round((px / base - 1) * 100, 2) if base and px else None
            events.append({"side": side, "fwd": fwd})
    def agg(side, n):
        return _agg([e["fwd"][n] for e in events if e["side"] == side])
    return {"date": latest.get("date"),
            "days": sum(1 for s in snaps if (s.get("date") or "") >= ETF_START),
            "events": len(events),
            "topBuy": [r for r in rows if r["amt"] > 0][:5],
            "topSell": [r for r in rows if r["amt"] < 0][:5],
            "buy": {f"d{n}": agg("buy", n) for n in (1, 5, 20)},
            "sell": {f"d{n}": agg("sell", n) for n in (1, 5, 20)},
            "start": ETF_START}


def build(minutes_dir="data/minutes", snaps=None, idx_changes=None):
    """彙總影子研究：{dayTypes, orb, vwapPullback, fibPullback, rsStrong, rsWeak, days}。"""
    snaps = snaps or []
    by_date = {s["date"]: s for s in snaps}
    idx_changes = idx_changes or {}
    day_types, orb, vwap, fib, rs_s, rs_w = {}, [], [], [], [], []
    days = 0
    for f in sorted(glob.glob(os.path.join(minutes_dir, "*.json.gz"))):
        day = os.path.basename(f)[:-8]
        try:
            bars_map = json.load(gzip.open(f, "rt"))
        except Exception:  # noqa: BLE001
            continue
        days += 1
        snap = by_date.get(day) or {}
        quotes = snap.get("quotes") or {}
        chgs = [(q["close"] / q["prev_close"] - 1) * 100 for q in quotes.values()
                if q.get("close") and q.get("prev_close")]
        up_ratio = sum(c > 0 for c in chgs) / len(chgs) if chgs else None
        avg_chg = sum(chgs) / len(chgs) if chgs else None
        dt = day_type(idx_changes.get(day), up_ratio, avg_chg)
        if dt:
            day_types[day] = dt
        for code, bars in bars_map.items():
            if len(code) != 4 or not code.isdigit():
                continue
            orb.append(orb_trade(bars))
            vwap.append(vwap_pullback_trade(bars))
            fib.append(fib_pullback_trade(bars))
            prev = (quotes.get(code) or {}).get("prev_close")
            r = rs_forward(bars, prev, idx_changes.get(day))
            if r:
                (rs_s if r[0] >= 2 else rs_w if r[0] <= -2 else []).append(r[1])
    return {"dayTypes": day_types, "orb": _agg(orb), "vwapPullback": _agg(vwap),
            "fibPullback": _agg(fib), "etfPassive": etf_passive(snaps),
            "rsStrong": _agg(rs_s), "rsWeak": _agg(rs_w), "days": days,
            "rebound": rebound_shadow(snaps), "squeeze": squeeze_shadow(snaps)}


# ---------- 蒙地卡羅重播影子（2026-12-28 使用者核准，借 day-trader-skill timemachine 概念） ----------
# 既有時光機（dt/timemachine.py）是進場前用波動率前向模擬單一候選先碰目標/停損機率；
# 本影子補的是事後驗證：拿歷史候選實際結算結果 bootstrap 重抽樣重播，
# 看期望值分布與「先碰目標 vs 先碰停損」實際率，並對照無漂移基準機率校準。
# 只記錄統計，不改選股/計分/停損目標/推播/分倉；不接任何 broker/API 下單
# （day-trader-skill 的 trader-broker 整支排除，只借 timemachine 重播概念）。
# 口徑：訊號統計（歷史候選實際進場結算，含 review 成本），非紙上資金裝得下口徑。
# 門檻：進場 n>=20 且先碰判定（目標/停損）>=20 才評估，未達明標證據不足。
MC_MIN_N = 20
_MC_ENTERED = ("target", "trail", "stop", "both", "close", "breakeven")
_MC_TARGET_FIRST = ("target", "trail")   # trail＝曾達目標後移動停損出場
_MC_STOP_FIRST = ("stop", "both")        # both＝同日都碰、保守先判停損（同 review 口徑）


def _pctile(sorted_vals, q):
    if not sorted_vals:
        return None
    i = min(len(sorted_vals) - 1, max(0, int(q * len(sorted_vals))))
    return round(sorted_vals[i], 2)


def mc_replay(reviews, n_paths=10000, seed=42):
    """歷史候選蒙地卡羅重播影子。

    reviews：{date: {"longs": [...], "shorts": [...]}}（review 結算列，
    含 result/netPct/entry/stop/target）。缺口做空無停損/目標距離，不納入。
    回傳先碰目標/停損/都沒碰實際率、bootstrap 期望值分布（每筆平均 netPct
    與累計 R）、無漂移基準機率校準（判定筆：預測 1/(1+rr) vs 實際先碰目標率）。
    """
    import random
    rows = []
    for date in sorted(reviews or {}):
        d = reviews[date] or {}
        for kind in ("longs", "shorts"):
            for t in d.get(kind) or []:
                if t.get("result") not in _MC_ENTERED or t.get("netPct") is None:
                    continue
                en, sp, tp = t.get("entry"), t.get("stop"), t.get("target")
                rr = (abs(tp - en) / abs(en - sp)
                      if en and sp and tp and en != sp else None)
                stop_pct = abs(en - sp) / en * 100 if en and sp else None
                rows.append({"date": date, "kind": kind, "result": t["result"],
                             "netPct": t["netPct"], "rr": rr,
                             "r": round(t["netPct"] / stop_pct, 3) if stop_pct else None})
    n = len(rows)
    base = {"n": n, "days": len({r["date"] for r in rows}),
            "from": rows[0]["date"] if rows else None,
            "to": rows[-1]["date"] if rows else None,
            "scope": "訊號統計（歷史候選實際進場結算含成本，非紙上資金口徑）",
            "minN": MC_MIN_N, "paths": n_paths}
    if not n:
        return {**base, "targetFirst": 0, "stopFirst": 0, "neither": 0,
                "decisive": 0, "avgPct": None, "ev": None, "cumR": None,
                "calib": None, "ready": False}
    tf = sum(r["result"] in _MC_TARGET_FIRST for r in rows)
    sf = sum(r["result"] in _MC_STOP_FIRST for r in rows)
    decisive_rows = [r for r in rows
                     if r["result"] in _MC_TARGET_FIRST + _MC_STOP_FIRST and r["rr"]]
    rng = random.Random(seed)
    nets = [r["netPct"] for r in rows]
    rs = [r["r"] for r in rows if r["r"] is not None]
    evs, cums = [], []
    for _ in range(n_paths):
        evs.append(sum(rng.choice(nets) for _ in range(n)) / n)
        if rs:
            cums.append(sum(rng.choice(rs) for _ in range(len(rs))))
    evs.sort(); cums.sort()
    calib = None
    if decisive_rows:
        pred = sum(1 / (1 + r["rr"]) for r in decisive_rows) / len(decisive_rows) * 100
        actual = sum(r["result"] in _MC_TARGET_FIRST
                     for r in decisive_rows) / len(decisive_rows) * 100
        boots = []
        hits = [1 if r["result"] in _MC_TARGET_FIRST else 0 for r in decisive_rows]
        for _ in range(n_paths):
            boots.append(sum(rng.choice(hits) for _ in hits) / len(hits) * 100)
        boots.sort()
        calib = {"decisive": len(decisive_rows), "predPct": round(pred, 1),
                 "actualPct": round(actual, 1), "gapPp": round(actual - pred, 1),
                 "ciLo": _pctile(boots, 0.05), "ciHi": _pctile(boots, 0.95)}
    return {**base, "targetFirst": tf, "stopFirst": sf, "neither": n - tf - sf,
            "targetPct": round(tf / n * 100, 1), "stopPct": round(sf / n * 100, 1),
            "neitherPct": round((n - tf - sf) / n * 100, 1),
            "decisive": len(decisive_rows),
            "avgPct": round(sum(nets) / n, 2),
            "ev": {"median": _pctile(evs, 0.5), "p5": _pctile(evs, 0.05),
                   "p95": _pctile(evs, 0.95),
                   "pPos": round(sum(e > 0 for e in evs) / len(evs) * 100, 1)},
            "cumR": ({"n": len(rs), "median": _pctile(cums, 0.5),
                      "p5": _pctile(cums, 0.05), "p95": _pctile(cums, 0.95)}
                     if rs else None),
            "calib": calib,
            "ready": bool(n >= MC_MIN_N and len(decisive_rows) >= MC_MIN_N)}


# ---------- 跌深反彈短打影子 A/B/C（2026-12-29 使用者拍板） ----------
# 定位：跌深後止跌確認的 1–5 日短打，只記錄不推播、不改選股、不佔分倉。
# A 價格版（跌深+RSI回升+站回MA5）／B 量價版（A+量縮止跌+反彈量增）／
# C 籌碼版（B+法人止賣；題材止跌與融資退潮無快照欄位，暫缺明標不補值）。
# 盤中 VWAP 型進場需盤中資料，快照版以「隔日開盤≤觸發收盤+2%且收盤≥開盤」
# 為站穩 proxy 明標；前向記錄不回推歷史灌樣本，同股 10 交易日去重。
# 升級門檻事先固定：前向 20 交易日、去重 n>=30、扣成本 PF>1.5、賺賠比>=1.5。
RB_START = "2026-12-29"
RB_COST = 0.671          # 來回成本 0.571% + 滑價 0.1%
RB_DEDUP_DAYS = 10


def _rsi(closes, n=14):
    if len(closes) <= n:
        return None
    gains = losses = 0.0
    for a, b in zip(closes[-n - 1:-1], closes[-n:]):
        d = b - a
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    if losses == 0:
        return 100.0
    return 100 - 100 / (1 + (gains / n) / (losses / n))


def _atr(bars, n=14):
    if len(bars) <= n:
        return None
    trs = []
    for prev, cur in zip(bars[-n - 1:-1], bars[-n:]):
        trs.append(max(cur["high"] - cur["low"],
                       abs(cur["high"] - prev["close"]),
                       abs(cur["low"] - prev["close"])))
    return sum(trs) / len(trs)


def _rb_pool(bars, insts):
    """bars: 至觸發日（含）的日K dict 列；回傳 pool 資訊或 None。"""
    if len(bars) < 40:
        return None
    q = bars[-1]
    otc = q.get("market") == "TPEX"
    closes = [b["close"] for b in bars]
    avg_val = sum(b["value"] for b in bars[-20:]) / 20
    if avg_val < (1e8 if otc else 2e8):
        return None
    ret10 = (closes[-1] / closes[-11] - 1) * 100
    ret20 = (closes[-1] / closes[-21] - 1) * 100
    lo10, hi10 = (-40, -15) if otc else (-35, -12)
    lo20, hi20 = (-45, -22) if otc else (-40, -18)
    if not (lo10 <= ret10 <= hi10 or lo20 <= ret20 <= hi20):
        return None
    hi60 = max(b["high"] for b in bars[-60:])
    dd = (closes[-1] / hi60 - 1) * 100
    if dd > -(25 if otc else 20):
        return None
    rsis = [_rsi(closes[:i + 1]) for i in range(len(closes) - 10, len(closes))]
    rsi_now = rsis[-1]
    if rsi_now is None or min(r for r in rsis if r is not None) >= (32 if otc else 35) \
            or rsi_now > (42 if otc else 45):
        return None
    atr = _atr(bars)
    if not atr or atr / closes[-1] * 100 > (8.5 if otc else 7.5):
        return None
    ma20 = sum(closes[-20:]) / 20
    dev = (closes[-1] / ma20 - 1) * 100
    if not (-(30 if otc else 25) <= dev <= -5):
        return None
    day_chg = (closes[-1] / closes[-2] - 1) * 100
    if day_chg > 7:            # 單日已大漲才發現不追
        return None
    wave_low = min(b["low"] for b in bars[-20:])
    # 止跌條件（至少 3 項才進 B/C 分層判斷，A 只看價格觸發）
    stab = []
    if bars[-1]["low"] > wave_low and bars[-2]["low"] > wave_low:
        stab.append("不破低")
    down_days = [b for b in bars[-5:] if b["close"] < b["open"]]
    if down_days and down_days[-1]["value"] <= 0.8 * avg_val:
        stab.append("量縮止跌")
    rng = q["high"] - q["low"]
    if rng > 0 and (min(q["open"] or q["close"], q["close"]) - q["low"]) / rng >= 0.4 \
            and q["close"] >= (q["high"] + q["low"]) / 2:
        stab.append("下影線收高")
    if rsi_now >= 38:
        stab.append("RSI回升")
    inst3 = insts[-3:]
    if len(inst3) == 3 and all(x is not None for x in inst3):
        net = sum((x.get("foreign") or 0) + (x.get("trust") or 0) for x in inst3)
        if net * closes[-1] >= -0.03 * avg_val:
            stab.append("法人止賣")
    ma5 = sum(closes[-5:]) / 5
    ma5_prev = sum(closes[-6:-1]) / 5
    ma10 = sum(closes[-10:]) / 10
    stop = wave_low - 0.5 * atr
    risk_pct = (closes[-1] - stop) / closes[-1] * 100
    target1 = max(ma10, ma20) if ma20 > closes[-1] else ma10
    rr = (target1 - closes[-1]) / (closes[-1] - stop) if closes[-1] > stop else 0
    trigger = bool(closes[-1] > ma5 and ma5 >= ma5_prev
                   and 1.0 * avg_val <= q["value"] <= 2.0 * avg_val
                   and risk_pct <= (7 if otc else 6) and rr >= 1.5)
    return {"code": q["code"], "name": q.get("name") or "", "otc": otc,
            "close": closes[-1], "ret10": round(ret10, 1), "ret20": round(ret20, 1),
            "dd60": round(dd, 1), "rsi": round(rsi_now, 1),
            "atrPct": round(atr / closes[-1] * 100, 2), "dev20": round(dev, 1),
            "avgValYi": round(avg_val / 1e8, 1), "stab": stab,
            "trigger": trigger, "stop": round(stop, 2),
            "target1": round(target1, 2), "rr": round(rr, 2),
            "_atr": atr, "_waveLow": wave_low, "_hi60": hi60}


def _rb_settle(entry, bars_after, info):
    """進場後最多 5 日結算：停損全出／目標1出一半、餘下目標2或破MA5或第5日收盤。
    資料不足且未出場回 None（未結算）。回傳扣成本報酬%。"""
    stop, t1 = info["stop"], info["target1"]
    fib382 = info["_waveLow"] + 0.382 * (info["_hi60"] - info["_waveLow"])
    t2 = max(fib382, entry + 2.5 * (entry - stop))
    half = None
    for k, b in enumerate(bars_after[:5]):
        if b["low"] <= stop:
            px = min(stop, b.get("open") or stop)   # 跳空跌破用開盤價，不假設停損價賣得掉（同 _sq_settle）
            gross = (px / entry - 1) * 100
            if half is not None:
                gross = (half + gross) / 2
            return round(gross - RB_COST, 2)
        if half is None and b["high"] >= t1:
            half = (t1 / entry - 1) * 100
        if half is not None and b["high"] >= t2:
            return round((half + (t2 / entry - 1) * 100) / 2 - RB_COST, 2)
        if k == 4:
            gross = (b["close"] / entry - 1) * 100
            if half is not None:
                gross = (half + gross) / 2
            return round(gross - RB_COST, 2)
    return None


def _rb_agg(rets):
    rets = [r for r in rets if r is not None]
    if not rets:
        return {"n": 0, "avgPct": None, "winRate": None, "pf": None,
                "payoff": None, "maxLoss": None}
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    return {"n": len(rets), "avgPct": round(sum(rets) / len(rets), 2),
            "winRate": round(len(wins) / len(rets) * 100),
            "pf": round(sum(wins) / abs(sum(losses)), 2) if losses and sum(losses) else None,
            "payoff": round((sum(wins) / len(wins)) / abs(sum(losses) / len(losses)), 2)
                      if wins and losses else None,
            "maxLoss": round(min(rets), 2)}


def rebound_shadow(snaps):
    """跌深反彈短打影子 A/B/C 彙總＋最新觀察池。"""
    snaps = sorted([s for s in (snaps or []) if s and s.get("quotes")],
                   key=lambda s: s.get("date") or "")
    empty = {"start": RB_START, "days": 0, "date": None, "pool": [],
             "groups": {g: _rb_agg([]) for g in "ABC"}, "open": 0,
             "note": "前向記錄；VWAP盤中型以隔日開盤站穩proxy；題材止跌/融資退潮無快照欄位暫缺"}
    if not snaps:
        return empty
    series = {}
    for i, s in enumerate(snaps):
        for code, q in (s.get("quotes") or {}).items():
            if len(code) != 4 or not code.isdigit() or not q.get("close"):
                continue
            series.setdefault(code, []).append(
                (i, {**q, "code": code}, (s.get("inst") or {}).get(code)))
    events = {g: [] for g in "ABC"}
    last_event, open_n = {}, 0
    for code, rows in series.items():
        for pos, (i, q, _inst) in enumerate(rows):
            if (snaps[i].get("date") or "") < RB_START:
                continue
            bars = [r[1] for r in rows[:pos + 1]]
            insts = [r[2] for r in rows[:pos + 1]]
            info = _rb_pool(bars, insts)
            if not info or not info["trigger"]:
                continue
            if code in last_event and i - last_event[code] <= RB_DEDUP_DAYS:
                continue
            nxt = rows[pos + 1][1] if pos + 1 < len(rows) else None
            if nxt is None:
                open_n += 1
                last_event[code] = i
                continue
            entry = nxt.get("open") or nxt["close"]
            if entry > info["close"] * 1.02 or nxt["close"] < entry:
                continue        # 開太高或站不穩不追（VWAP proxy）
            last_event[code] = i
            after = [r[1] for r in rows[pos + 1:pos + 6]]
            ret = _rb_settle(entry, after, info)
            if ret is None:
                open_n += 1
                continue
            events["A"].append(ret)
            if "量縮止跌" in info["stab"] and len(info["stab"]) >= 3:
                events["B"].append(ret)
                if "法人止賣" in info["stab"]:
                    events["C"].append(ret)
    pool = []
    for code, rows in series.items():
        if rows[-1][0] != len(snaps) - 1:
            continue
        info = _rb_pool([r[1] for r in rows], [r[2] for r in rows])
        if info:
            pool.append({k: v for k, v in info.items() if not k.startswith("_")})
    pool.sort(key=lambda r: -r["avgValYi"])
    return {**empty, "date": snaps[-1].get("date"),
            "days": sum(1 for s in snaps if (s.get("date") or "") >= RB_START),
            "pool": pool[:10], "poolN": len(pool), "open": open_n,
            "groups": {g: _rb_agg(events[g]) for g in "ABC"}}


# ---------- TTM Squeeze 波動壓縮突破影子 A/B/C（2026-12-30 使用者拍板） ----------
# 概念借 TTM Squeeze（只借概念、自行實作，未抄任何 repo 程式碼）：布林通道(20,2σ)
# 縮進 Keltner 通道(EMA20 ± 1.5×ATR20) 內＝波動壓縮；壓縮只說「要動」不說方向，
# 釋放日收盤突破壓縮區間上緣才算向上觸發。日線版、盤後計算、隔日開盤進場，
# 避開盤中輪詢延遲與未收盤 K 線重繪。只記錄不推播、不改選股、不佔分倉；
# 2026-12-30 起前向記錄不回推，同股 10 交易日去重。
# A 壓縮≥6日後釋放＋突破上緣／B A＋成交值≥20日均1.5倍／
# C B＋法人轉買（觸發日外資+投信>0，盤後公布、隔日進場無 look-ahead；
# 題材資金占比止跌無快照欄位，暫缺明標不補值）。
# 停損＝壓縮區間下緣與進場−1×ATR20 取較近者，距離上限上市6%/上櫃7%超過不計；
# 目標 1.5R 出一半、2.5R 出餘下，最長持有 5 日；扣成本 0.571%+滑價 0.1%。
# 鎖漲停買不到標 miss 不計成交；鎖跌停當日賣不掉，順延到下一個可賣日開盤。
# 升級門檻事先固定：前向 20 交易日、去重 n>=30、扣成本 PF>1.5，
# 且 B/C 明顯優於 A 才保留額外條件。
SQ_START = "2026-12-30"
SQ_MIN_DAYS = 6
SQ_DEDUP_DAYS = 10
SQ_VOL_RATIO = 1.5


def _ema(vals, n=20):
    k = 2 / (n + 1)
    e = vals[0]
    for v in vals[1:]:
        e = v * k + e * (1 - k)
    return e


def _squeeze_on(bars):
    """bars 至當日（含）；布林(20,2σ) 是否在 Keltner(EMA20±1.5ATR20) 內。資料不足回 None。"""
    if len(bars) < 21:
        return None
    closes = [b["close"] for b in bars[-20:]]
    mid = sum(closes) / 20
    sd = (sum((c - mid) ** 2 for c in closes) / 20) ** 0.5
    atr = _atr(bars, 20)
    if not atr:
        return None
    ema = _ema([b["close"] for b in bars[-60:]], 20)
    return mid + 2 * sd <= ema + 1.5 * atr and mid - 2 * sd >= ema - 1.5 * atr


def _sq_info(bars, inst):
    """觸發日判斷：前 SQ_MIN_DAYS 日以上壓縮、今日釋放且收盤突破壓縮區間上緣。
    回傳 info 或 None。bars 至觸發日（含），inst 為觸發日法人 dict 或 None。"""
    if len(bars) < 30:
        return None
    q = bars[-1]
    otc = q.get("market") == "TPEX"
    avg_val = sum(b["value"] for b in bars[-21:-1]) / 20   # 前 20 日均（不含觸發日，量比才不被自己稀釋）
    if avg_val < (1e8 if otc else 2e8):
        return None
    if _squeeze_on(bars):
        return None                      # 還在壓縮，未釋放
    days = 0
    for end in range(len(bars) - 1, 20, -1):
        if _squeeze_on(bars[:end]):
            days += 1
        else:
            break
    if days < SQ_MIN_DAYS:
        return None
    zone = bars[-1 - days:-1]
    hi, lo = max(b["high"] for b in zone), min(b["low"] for b in zone)
    if q["close"] <= hi:
        return None                      # 釋放但沒向上突破（方向未確認）
    atr = _atr(bars, 20)
    return {"code": q["code"], "name": q.get("name") or "", "otc": otc,
            "close": q["close"], "sqDays": days, "zoneHi": round(hi, 2),
            "zoneLo": round(lo, 2), "avgValYi": round(avg_val / 1e8, 1),
            "volRatio": round(q["value"] / avg_val, 2),
            "instBuy": bool(inst and (inst.get("foreign") or 0) + (inst.get("trust") or 0) > 0),
            "_atr": atr, "_lo": lo}


def _locked_down(b, prev_close):
    return bool(prev_close and b["high"] == b["low"] == b["close"]
                and b["close"] / prev_close - 1 <= -0.094)


def _sq_settle(entry, bars_after, info, prev_close):
    """進場後結算（最多 5 日，鎖跌停順延）。回傳扣成本報酬%；資料不足回 None。"""
    stop = max(info["_lo"], entry - info["_atr"])
    risk = entry - stop
    if risk <= 0:
        return None
    t1, t2 = entry + 1.5 * risk, entry + 2.5 * risk
    half, prev = None, prev_close
    for k, b in enumerate(bars_after):
        locked = _locked_down(b, prev)
        if k > 4 and not locked:         # 第 5 日鎖跌停：第一個賣得掉的日子開盤出
            gross = ((b["open"] or b["close"]) / entry - 1) * 100
            return round((gross if half is None else (half + gross) / 2) - RB_COST, 2)
        if not locked and b["low"] <= stop:
            px = min(stop, b["open"] or stop)   # 跳空跌破以開盤計，不假設停損價成交
            gross = (px / entry - 1) * 100
            if half is not None:
                gross = (half + gross) / 2
            return round(gross - RB_COST, 2)
        if not locked and half is None and b["high"] >= t1:
            half = (t1 / entry - 1) * 100
        if not locked and half is not None and b["high"] >= t2:
            return round((half + (t2 / entry - 1) * 100) / 2 - RB_COST, 2)
        if k == 4 and not locked:
            gross = (b["close"] / entry - 1) * 100
            if half is not None:
                gross = (half + gross) / 2
            return round(gross - RB_COST, 2)
        prev = b["close"]
        if k >= 9:
            break                        # 鎖跌停順延上限，避免無限持有
    return None


def squeeze_shadow(snaps):
    """TTM Squeeze 影子 A/B/C 彙總＋最新壓縮中名單（還沒動、快要動的觀察池）。"""
    snaps = sorted([s for s in (snaps or []) if s and s.get("quotes")],
                   key=lambda s: s.get("date") or "")
    empty = {"start": SQ_START, "days": 0, "date": None, "pool": [], "poolN": 0,
             "groups": {g: _rb_agg([]) for g in "ABC"}, "open": 0, "miss": 0,
             "note": "前向記錄；題材止跌無快照欄位暫缺，C組以法人轉買判定"}
    if not snaps:
        return empty
    series = {}
    for i, s in enumerate(snaps):
        for code, q in (s.get("quotes") or {}).items():
            if len(code) != 4 or not code.isdigit() or code.startswith("00") or not q.get("close"):
                continue
            series.setdefault(code, []).append(
                (i, {**q, "code": code}, (s.get("inst") or {}).get(code)))
    events = {g: [] for g in "ABC"}
    last_event, open_n, miss = {}, 0, 0
    for code, rows in series.items():
        for pos, (i, q, inst) in enumerate(rows):
            if (snaps[i].get("date") or "") < SQ_START:
                continue
            info = _sq_info([r[1] for r in rows[:pos + 1]], inst)
            if not info:
                continue
            if code in last_event and i - last_event[code] <= SQ_DEDUP_DAYS:
                continue
            nxt = rows[pos + 1][1] if pos + 1 < len(rows) else None
            if nxt is None:
                open_n += 1
                last_event[code] = i
                continue
            entry = nxt.get("open") or nxt["close"]
            # 開太高不追；開盤鎖漲停買不到（高低收同價且漲幅≥9.4%）
            if entry > info["close"] * 1.02 or (
                    nxt["high"] == nxt["low"] == nxt["close"]
                    and info["close"] and nxt["close"] / info["close"] - 1 >= 0.094):
                miss += 1
                last_event[code] = i
                continue
            stop = max(info["_lo"], entry - info["_atr"])
            if entry <= stop or (entry - stop) / entry * 100 > (7 if info["otc"] else 6):   # 開盤就跌破停損：不進場，不能一直掛在未結算
                miss += 1                # 停損距離超過上限不計，不放寬
                last_event[code] = i
                continue
            last_event[code] = i
            ret = _sq_settle(entry, [r[1] for r in rows[pos + 1:pos + 11]], info, info["close"])
            if ret is None:
                open_n += 1
                continue
            events["A"].append(ret)
            if info["volRatio"] >= SQ_VOL_RATIO:
                events["B"].append(ret)
                if info["instBuy"]:
                    events["C"].append(ret)
    pool = []
    for code, rows in series.items():
        if rows[-1][0] != len(snaps) - 1 or len(rows) < 30:
            continue
        bars = [r[1] for r in rows]
        avg_val = sum(b["value"] for b in bars[-20:]) / 20
        otc = bars[-1].get("market") == "TPEX"
        if avg_val < (1e8 if otc else 2e8) or not _squeeze_on(bars):
            continue
        days = 0
        for end in range(len(bars), 20, -1):
            if _squeeze_on(bars[:end]):
                days += 1
            else:
                break
        if days < SQ_MIN_DAYS:
            continue
        zone = bars[-days:]
        pool.append({"code": code, "name": bars[-1].get("name") or "",
                     "close": bars[-1]["close"], "sqDays": days,
                     "zoneHi": round(max(b["high"] for b in zone), 2),
                     "zoneLo": round(min(b["low"] for b in zone), 2),
                     "avgValYi": round(avg_val / 1e8, 1)})
    pool.sort(key=lambda r: -r["avgValYi"])
    return {**empty, "date": snaps[-1].get("date"),
            "days": sum(1 for s in snaps if (s.get("date") or "") >= SQ_START),
            "pool": pool[:10], "poolN": len(pool), "open": open_n, "miss": miss,
            "groups": {g: _rb_agg(events[g]) for g in "ABC"}}
