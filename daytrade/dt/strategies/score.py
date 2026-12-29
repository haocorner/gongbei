"""策略評分與分級（2026-12-29 使用者要求補上）。只顯示與記錄：不篩選訊號、不改符合條件的判斷、不進候選與推播。

每個策略各自滿分 100，不同策略的分數不能互相比，也不加總。跟首頁候選的 A／B／C 分級（signal_watch.py）是兩套東西。
權重：主力潛伏照 ChatGPT 規劃的例子，其他七個在 2026-12-29 跑分級回測之前定好，全部還沒有驗證過；跑完沒有回頭調整。
算法：每個項目在「剛好符合條件」到「很強」之間線性給 0～1 分。缺資料的項目不給分也不扣分，用其他項目換算成 100，
  另外標資料完整度；完整度低於 60% 不評分。同一個因素在同一個策略只算一次。
營收、EPS 只有最新一期，所以回測的分數不含基本面（主力潛伏的完整度因此最多 90%）。
生命週期是狀態，不是強弱，沒有評分。
"""
from ..marks import candle_quality
from .panel import mean

WEIGHTS = {
    "accumulate": {"法人籌碼": 25, "價量結構": 25, "技術位置": 20, "趨勢強度": 15, "基本面": 10, "流動性": 5},
    "pullback": {"趨勢強度": 30, "貼近支撐": 25, "回檔量縮": 20, "轉強K棒": 15, "法人籌碼": 10},
    "breakout": {"突破量能": 30, "箱型緊縮": 25, "收盤位置": 20, "不追高": 15, "法人籌碼": 10},
    "strength": {"相對強度": 40, "趨勢強度": 20, "抗跌": 20, "乖離不大": 15, "流動性": 5},
    "inst": {"買超占量": 35, "買超天數": 25, "股價未漲多": 15, "外資投信同買": 15, "站穩月線": 10},
    "rotation": {"輪替分數": 40, "落後族群": 25, "個股趨勢": 20, "量能": 15},
    "growth": {"營收年增": 30, "營收加速": 25, "EPS動能": 25, "技術位置": 15, "流動性": 5},
    "reversal": {"跌深": 25, "動能回升": 30, "量能": 20, "離低點": 10, "法人籌碼": 15},
}
GRADES = (("A", 85), ("B", 75), ("C", 65), ("D", 0))
MIN_FULL = 60


def ramp(x, lo, hi):
    """lo → 0、hi → 1，中間線性（hi 可以小於 lo）；缺資料回 None。"""
    return None if x is None else max(0.0, min(1.0, (x - lo) / (hi - lo)))


def _both(a, b, wa):
    """同一項目裡兩個觀察值合成。"""
    return a * wa + b * (1 - wa)


def parts(p, code, t, name, ctx):
    """{項目: 0～1 或 None}，項目名稱要跟 WEIGHTS 一致。"""
    b = p.bars[code]
    c, m20, m60 = b.c[t], b.ma(t, 20), b.ma(t, 60)
    i5, i20 = b.inst(t, 5), b.inst(t, 20)
    v5, v20 = sum(b.v[t - 4:t + 1]), sum(b.v[t - 19:t + 1])
    inst5 = ramp(i5 / v5 if i5 is not None else None, 0, 0.05)
    slope = m20 / b.ma(t - 5, 20) - 1
    liquid = ramp(mean(b.val[t - 19:t + 1]) / (p.min_tpex if b.market == "TPEX" else p.min_value), 1, 5)
    vr20 = b.v[t] / mean(b.v[t - 20:t])
    if name == "accumulate":
        up = [b.v[j] for j in range(t - 19, t + 1) if b.c[j] > b.c[j - 1]]
        dn = [b.v[j] for j in range(t - 19, t + 1) if b.c[j] < b.c[j - 1]]
        rng = lambda a, z: max(b.h[a:z]) / min(b.l[a:z]) - 1
        return {"法人籌碼": ramp(i20 / v20 if i20 is not None else None, 0, 0.05),
                "價量結構": _both(ramp(mean(up) / mean(dn), 1.1, 1.8), ramp(rng(t - 9, t + 1) / rng(t - 29, t - 9), 1.0, 0.4), 0.6),
                "技術位置": ramp(abs(c / m20 - 1), 0.05, 0), "趨勢強度": ramp(slope, -0.01, 0.01),
                "基本面": ramp((ctx.fund.get(code) or {}).get("yoy"), 0, 30), "流動性": liquid}
    if name == "pullback":
        near = m20 if b.l[t] <= m20 * 1.02 and c >= m20 else m60
        q = candle_quality({"open": b.o[t], "high": b.h[t], "low": b.l[t], "close": c})
        return {"趨勢強度": ramp(m20 / m60 - 1, 0, 0.10), "貼近支撐": ramp(c / near - 1, 0.05, 0), "回檔量縮": ramp(v5 / 5 / (v20 / 20), 1.0, 0.5),
                "轉強K棒": ramp(q.get("candleQ"), 50, 90), "法人籌碼": inst5}
    if name == "breakout":
        top, bot = max(b.h[t - 20:t]), min(b.l[t - 20:t])
        return {"突破量能": ramp(vr20, 1.5, 4), "箱型緊縮": ramp(top / bot - 1, 0.15, 0.06), "收盤位置": ramp((c - b.l[t]) / (b.h[t] - b.l[t]), 0.7, 1),
                "不追高": ramp(c / top - 1, 0.06, 0), "法人籌碼": inst5}
    if name == "strength":
        dn = [(b.c[j] / b.c[j - 1] - 1) - x for j in range(t - 19, t + 1) if (x := p.index_ret(j, 1)) is not None and x < 0]
        return {"相對強度": ramp(ctx.rs.get(code), 90, 100), "趨勢強度": ramp(m20 / m60 - 1, 0, 0.15), "抗跌": ramp(mean(dn) if dn else None, 0, 0.01),
                "乖離不大": ramp(c / m20 - 1, 0.10, 0), "流動性": liquid}
    if name == "inst":
        f, tr = sum(b.f[t - 19:t + 1]), sum(b.t[t - 19:t + 1])
        return {"買超占量": ramp(i20 / v20, 0.03, 0.12), "買超天數": ramp(sum(b.f[j] + b.t[j] > 0 for j in range(t - 19, t + 1)), 12, 18),
                "股價未漲多": ramp(c / b.c[t - 20] - 1, 0.10, 0), "外資投信同買": ramp(min(f, tr) / (f + tr), 0, 0.3), "站穩月線": ramp(c / m20 - 1, 0, 0.03)}
    if name == "rotation":
        s = ctx.rot[p.sectors[code]]
        return {"輪替分數": ramp(s["score"], 50, 90), "落後族群": ramp(s["med5"] - (c / b.c[t - 5] - 1), 0, 0.06), "個股趨勢": ramp(slope, 0, 0.02),
                "量能": ramp(vr20, 1, 2.5)}
    if name == "growth":
        e = ctx.fund[code]
        return {"營收年增": ramp(e["yoy"], 20, 60), "營收加速": ramp(e["yoy"] - e["cyoy"], 0, 20),
                "EPS動能": ramp((e["eps"] * 4 / e["q"]) / (c / b.k[t] / e["pe"]) - 1, 0, 0.3), "技術位置": ramp(c / m60 - 1, 0.15, 0), "流動性": liquid}
    if name == "reversal":
        from .rules import rsi
        return {"跌深": ramp(c / max(b.h[t - 59:t + 1]) - 1, -0.20, -0.40), "動能回升": ramp(rsi(b.c[t - 14:t + 1]), 40, 55),
                "量能": ramp(b.v[t] / mean(b.v[t - 5:t]), 1, 2), "離低點": ramp(c / min(b.l[t - 19:t + 1]) - 1, 0.02, 0.08), "法人籌碼": inst5}
    return {}


def grade(score):
    return None if score is None else next(g for g, lo in GRADES if score >= lo)


def rate(p, code, t, name, ctx):
    """{"score", "grade", "full"（資料完整度 %）, "parts": {項目: 得分或 None}}。"""
    w, x = WEIGHTS[name], parts(p, code, t, name, ctx)
    full = sum(v for k, v in w.items() if x[k] is not None)
    got = sum(v * x[k] for k, v in w.items() if x[k] is not None)
    s = round(got / full * 100) if full >= MIN_FULL else None
    return {"score": s, "grade": grade(s), "full": full, "parts": {k: None if x[k] is None else round(w[k] * x[k], 1) for k in w}}
