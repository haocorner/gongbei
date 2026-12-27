"""影子研究（2026-12-24 使用者追加）：Day-type／ORB 回測／VWAP 回踩／盤中 RS；
2026-12-26 使用者拍板追加斐波回踩（5 分 K BOS＋回踩 0.7–0.79 區）。
2026-12-27 使用者拍板追加 ETF 被動買賣盤推估影子（見 etf_passive）。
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
    for t, px, _ in rest:
        if px > hi:   # 突破進場（取樣價）
            exit_px = rest[-1][1]
            for _, p2, _ in rest:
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
            "rsStrong": _agg(rs_s), "rsWeak": _agg(rs_w), "days": days}
