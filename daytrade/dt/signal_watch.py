"""五方向觀察（2026-12-29 使用者拍板「四項都做」）：盤前盤勢燈號、候選階段／法人類型／A-B-C 分級、新舊策略並排。
只顯示與記錄：不增減候選、不改排序、計分、停損停利與推播。門檻在上線前定好（與 12/29 回測同一套），累積期間不調。

- 燈號（只用前一個交易日收盤前的資料）：加權對 20 日線、櫃買對 20 日線（個股成交值加權推估）、近 5 日上漲家數比是否過半、
  成交值高於 20 日均量時當天的漲跌，各 +1／−1；合計 ≥ 2 做多、≤ −2 做空、其餘休息。台指夜盤另列參考，不計分。
- 階段：漲多（離月線 >15% 或 5 日漲 >15%）→ 回測不破（10 日內突破前高、拉回沒跌破、仍收在前高上）→ 剛發動（5 日內站上月線，
  或創 20 日新高且離月線 ≤10%）→ 其他，依序判斷。
- 法人：疑似被動大單（投信 ≥ 成交量 15% 且 ≥3 億；是推估，沒有 ETF 申贖資料可以確認）→ 逆勢承接（5 日跌 ≥3%、法人 5 日淨買 ≥3%）
  → 漲但法人賣 → 連買／連賣 ≥3 天 → 不明顯。
- 分級：燈號順向 ±1、階段（做多：剛發動或回測不破 +1、漲多 −1；做空：漲多 +1）、法人 5 日淨買賣順向 ±1、量比 ≥2.5 +1；
  ≥2 為 A、1 為 B、≤0 為 C。沒有法人資料就不計那一分。
"""
import math

from . import review
from .regime import day_return

START = "2026-12-30"       # 從這個交易日開始累積，之前的不回推
LOOK = 60                  # 讀幾天快照
MIN_DAYS = 25
MIN_TRADES = 20            # 每組滿這個筆數才比較（與模擬帳戶同標準）
MIN_INST = 500             # 當天法人資料至少幾檔才算有資料
LABELS = ("做多", "休息", "做空")
OPEN_HIGH = 0.3            # 大盤開盤跳空超過這個 % 算開高


def _sign(x):
    return (x > 0) - (x < 0)


def _mean(xs):
    return sum(xs) / len(xs)


def market_light(snaps, taiex, night=None):
    """盤前燈號。snaps：舊到新的快照；taiex：{日期: 收盤}。資料不足回 None。"""
    snaps = [s for s in snaps or [] if s and s.get("quotes")]
    if len(snaps) < MIN_DAYS:
        return None
    asof = snaps[-1]["date"]
    closes = [v for d, v in sorted((taiex or {}).items()) if d <= asof]
    if asof not in (taiex or {}) or len(closes) < 21:
        return None
    lvl, otc = 1.0, []
    for s in snaps:
        lvl *= 1 + (day_return({"quotes": {c: q for c, q in s["quotes"].items() if q.get("market") == "TPEX"}}) or 0)
        otc.append(lvl)
    adv = []
    for s in snaps[-5:]:
        ch = [_sign(q["close"] - q["prev_close"]) for q in s["quotes"].values() if q.get("close") and q.get("prev_close")]
        moved = [x for x in ch if x]
        if not moved:
            return None
        adv.append(moved.count(1) / len(moved))
    vals = [sum(q.get("value") or 0 for q in s["quotes"].values()) for s in snaps[-20:]]
    vr = vals[-1] / _mean(vals) if sum(vals) else 0
    tx20 = (closes[-1] / _mean(closes[-20:]) - 1) * 100
    otc20 = (otc[-1] / _mean(otc[-20:]) - 1) * 100
    chg = (closes[-1] / closes[-2] - 1) * 100
    parts = [{"k": "加權離月線", "v": round(tx20, 2), "s": _sign(tx20)},
             {"k": "櫃買離月線（推估）", "v": round(otc20, 2), "s": _sign(otc20)},
             {"k": "近 5 日上漲家數比", "v": round(_mean(adv) * 100, 1), "s": _sign(_mean(adv) - 0.5)},
             {"k": "成交值÷20 日均", "v": round(vr, 2), "s": _sign(chg) if vr > 1 else 0}]
    score = sum(p["s"] for p in parts)
    return {"label": "做多" if score >= 2 else "做空" if score <= -2 else "休息", "score": score, "asof": asof,
            "parts": parts, "night": night}


def stage(hist):
    """hist：個股日 K（舊到新，含選股當天）。至少 21 根，不夠回 None。"""
    rows = [q for q in hist or [] if q.get("close") and q.get("high") and q.get("low")]
    if len(rows) < 21:
        return None
    cl, last, look = [q["close"] for q in rows], rows[-1], rows[-21:-1]
    ma = lambda j=0: _mean(cl[len(cl) - j - 20:len(cl) - j])
    ma20 = ma()
    dev, g5 = (cl[-1] / ma20 - 1) * 100, (cl[-1] / cl[-6] - 1) * 100
    if dev > 15 or g5 > 15:
        return "漲多"
    prev_hi = max(q["high"] for q in look[:-10])
    if any(q["close"] > prev_hi for q in look[-10:]) and min(q["low"] for q in look[-5:] + [last]) <= prev_hi * 1.02 \
            and min(q["close"] for q in look[-5:]) >= prev_hi * 0.97 and cl[-1] >= prev_hi:
        return "回測不破"
    crossed = cl[-1] > ma20 and any(cl[-1 - j] <= ma(j) for j in range(1, 6) if len(cl) >= 20 + j)
    if crossed or (cl[-1] > max(q["high"] for q in look) and dev <= 10):
        return "剛發動"
    return "其他"


def _run(xs):
    """最近連買（正）／連賣（負）天數；沒資料或 0 就停。"""
    n = 0
    for x in reversed(xs):
        if not x or (n and (x > 0) != (n > 0)):
            break
        n += 1 if x > 0 else -1
    return n


def inst_flow(hist, insts):
    """hist：個股日 K；insts：最近幾天（舊到新、最後一天＝選股當天）的 {"foreign","trust"}，當天全市場沒資料放 None。
    回傳 (類型, 5 日淨買超占成交量 %)；缺資料回 (None, None)。"""
    if len(insts or []) < 5 or any(x is None for x in insts[-5:]) or len(hist or []) < 6:
        return None, None
    q, f, t = hist[-1], [None if x is None else x.get("foreign") or 0 for x in insts], [None if x is None else x.get("trust") or 0 for x in insts]
    vol5 = sum(b.get("volume") or 0 for b in hist[-5:])
    if not vol5 or not q.get("volume"):
        return None, None
    net5, g5 = (sum(f[-5:]) + sum(t[-5:])) / vol5 * 100, (q["close"] / hist[-6]["close"] - 1) * 100
    if abs(t[-1]) / q["volume"] >= 0.15 and abs(t[-1]) * q["close"] >= 3e8:
        kind = "疑似被動大單"
    elif g5 <= -3 and net5 >= 3:
        kind = "逆勢承接"
    elif g5 >= 3 and net5 <= -3:
        kind = "漲但法人賣"
    else:
        rf, rt = _run(f), _run(t)
        up, dn = max(rf, rt) >= 3, min(rf, rt) <= -3
        kind = "連續買超" if up and not dn else "連續賣超" if dn and not up else "不明顯"
    return kind, round(net5, 1)


def grade(light, stg, net5, vol_ratio, short=False):
    """回傳 (級別, 分數, 理由)。燈號或階段缺資料不分級。"""
    if not light or not stg:
        return None, None, []
    pts, side = [], -1 if short else 1
    s = {"做多": 1, "做空": -1}.get(light["label"], 0) * side
    pts.append(("盤勢", s))
    pts.append((stg, (1 if stg == "漲多" else 0) if short else 1 if stg in ("剛發動", "回測不破") else -1 if stg == "漲多" else 0))
    if net5 is not None:
        pts.append(("法人", 1 if net5 * side >= 3 else -1 if net5 * side <= -3 else 0))
    pts.append(("量比", 1 if (vol_ratio or 0) >= 2.5 else 0))
    n = sum(p for _, p in pts)
    return "A" if n >= 2 else "B" if n == 1 else "C", n, [f"{k}{p:+d}" for k, p in pts if p]


def annotate(result, snaps, taiex, night=None):
    """在既有候選上加 light／stage／instType／grade 欄位；名單與順序不動。"""
    if not result:
        return None
    snaps = [s for s in snaps or [] if s]
    light = market_light(snaps, taiex, night)
    result["light"] = light
    for short, picks in ((False, result.get("picks") or []), (True, (result.get("shorts") or {}).get("picks") or [])):
        for p in picks:
            code = p["symbol"]
            hist = [s["quotes"][code] for s in snaps if code in s["quotes"]]
            insts = [(s["inst"].get(code) or {}) if len(s.get("inst") or {}) >= MIN_INST else None for s in snaps[-10:]]
            stg = stage(hist)
            kind, net5 = inst_flow(hist, insts)
            g, pts, why = grade(light, stg, net5, p.get("volumeRatio"), short)
            p.update(stage=stg, instType=kind, instNet5=net5, grade=g, gradePts=pts, gradeWhy=why)
    return light


# ---------- 績效並排 ----------
def hold_net(r, rc, short=False):
    """同一筆進場、不設停損抱到收盤的淨報酬 %：不受日 K 推估先後影響，用來比選股好壞。沒進場回 None。"""
    en, c = r.get("entry"), r.get("close")
    if r.get("netPct") is None or not en or not c:
        return None
    n = rc["shares"]
    buy, sell = (c * n, en * n) if short else (en * n, c * n)
    return round((sell - buy - review._cost(buy, sell, rc, short=short)) / (en * n) * 100, 2)


_aligned = lambda r: r["light"] == "做多" and r["stage"] != "漲多" and not (r.get("instNet5") is not None and r["instNet5"] <= -3)
VERSIONS = {
    "long": [("原始（現行）", lambda r: True), ("盤前偏空日不做", lambda r: r["light"] != "做空"), ("排除漲多", lambda r: r["stage"] != "漲多"),
             ("盤勢、階段、法人都順", _aligned), ("只做 A 級", lambda r: r["grade"] == "A"),
             ("大盤沒開高才做", lambda r: r.get("mktOpen") is not None and r["mktOpen"] <= OPEN_HIGH)],
    "short": [("原始（現行）", lambda r: True), ("盤前偏多日不做", lambda r: r["light"] != "做多"), ("只做漲多後轉弱", lambda r: r["stage"] == "漲多"),
              ("只做 A 級", lambda r: r["grade"] == "A"),
              ("大盤沒開高才做", lambda r: r.get("mktOpen") is not None and r["mktOpen"] <= OPEN_HIGH)]}


def compare(rows, stats, short=False):
    """各版本用同一批候選、同一套結算：plan＝照網站現行出場，hold＝抱到收盤；byLight＝依盤前燈號。"""
    rs = [r for r in rows if r["date"] >= START and r.get("light") and r.get("stage")]
    two = lambda g: {"plan": stats(g), "hold": stats([{"netPct": r.get("holdPct")} for r in g])}
    out = [{"label": k, **two(g), "byLight": [{"label": x, **two([r for r in g if r["light"] == x])} for x in LABELS]}
           for k, f in VERSIONS["short" if short else "long"] for g in [[r for r in rs if f(r)]]]
    grp = lambda key: [{"label": x, **two([r for r in rs if r.get(key) == x])} for x in dict.fromkeys(sorted(r[key] for r in rs if r.get(key)))]
    return {"n": len(rs), "versions": out, "byStage": grp("stage"), "byInst": grp("instType"), "byGrade": grp("grade")}


def light_record(lights, changes):
    """燈號準不準：lights＝{日期: 燈號}，changes＝{日期: 加權當日漲跌 %}。做多日收漲、做空日收跌算對；休息不算對錯。"""
    days = [{"date": d, "label": x["label"], "score": x["score"], "chg": None if changes.get(d) is None else round(changes[d], 2)}
            for d, x in sorted(lights.items()) if d >= START and x]
    done = [r for r in days if r["chg"] is not None and math.isfinite(r["chg"])]
    groups = []
    for k in LABELS:
        g = [r["chg"] for r in done if r["label"] == k]
        hit = sum((x > 0) if k == "做多" else (x < 0) for x in g) if k != "休息" else None
        groups.append({"label": k, "days": len(g), "hit": hit, "avg": round(_mean(g), 2) if g else None})
    return {"days": days[::-1], "groups": groups}
