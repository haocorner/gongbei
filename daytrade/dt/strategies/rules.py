"""八種選股規則（第九種「生命週期」在 lifecycle.py）。只產生影子訊號：不進候選、不計分、不推播。

門檻在 2026-12-29 跑回測之前就定好，跑完沒有回頭調整；要改門檻請由使用者拍板，並在這裡附日期。
每個規則：fn(panel, code, t, ctx) → None（不符合或缺資料）或 {"kind": 類型, "facts": {判斷數值}, "level": 失效價（還原價）}
"""
from ..swing import _atr
from .panel import mean

NAMES = {"accumulate": "主力潛伏", "pullback": "多頭回檔", "breakout": "箱型突破", "strength": "相對強度",
         "inst": "法人布局", "rotation": "產業輪動", "growth": "營收獲利成長", "reversal": "超跌反轉", "lifecycle": "生命週期"}
DESC = {
    "accumulate": "20 日漲跌 −8～+12%、近 10 日振幅小於前 20 日、上漲日均量 > 下跌日 1.1 倍、離月線 5% 與季線 10% 內、法人 5 日與 20 日都淨買（以法人代替，沒有主力分點資料）",
    "pullback": "月線 > 季線且都上揚、離 20 日高點至少 3%、回測月線或季線 2% 內並守住、5 日均量 < 20 日均量、收紅且收漲",
    "breakout": "前 20 日箱型振幅 ≤ 15%、收盤過箱頂、量 > 20 日均量 1.5 倍、收在當日上緣 30%、跳空 < 4%",
    "strength": "20／60／120 日報酬與產業強度的全市場百分位加權 ≥ 90、20 與 60 日都贏加權指數、收盤 > 月線 > 季線、離月線 ≤ 10%、大盤下跌日平均比大盤抗跌",
    "inst": "外資＋投信 20 日淨買 ≥ 成交量 3%、5 日仍淨買、20 天裡至少 12 天買超、20 日漲幅 ≤ 10%、站上月線；排除投信單日占量 ≥ 15% 且 ≥ 3 億（疑似被動大單）與法人轉賣",
    "rotation": "產業輪替中（輪替分數達標）或資金初期流入（5 日占比是前 20 日 1.15 倍以上、上漲家數過半），選族群裡 5 日漲幅低於中位數、站上月線且月線上揚的股票",
    "growth": "單月營收年增 ≥ 20% 且高於累計年增、上期資料有存時年增沒有變差、年化 EPS ≥ 近四季、收盤在月線上且離季線 ≤ 15%",
    "reversal": "比 60 日高點低至少 20%、前 10 日 RSI 曾 < 30 現在站回 40、MACD 柱連兩天縮短、量 > 前 5 日均量、最近 2 天沒有再破 20 日低點、站上 5 日線",
    "lifecycle": "潛伏 → 發動 → 主升 → 高檔震盪 → 衰退，逐日保存狀態與轉換原因",
}
MERGED = {"reversal": "跌深好股"}      # 2026-12-29 使用者拍板：超跌反轉的訊號幾乎都符合跌深好股的條件，不再另外列；舊紀錄保留
GROWTH_ONE = "營收加速（只有一期，待累積）"   # 沒有上一期可比，條件少一關；2026-12-29 使用者拍板先不進模擬倉
PICKERS = ("accumulate", "pullback", "breakout", "strength", "inst", "rotation", "growth", "reversal")
PASSIVE_VOL, PASSIVE_AMT = 0.15, 3e8


def r1(x):
    return round(x * 100, 1)


def rsi(cl, n=14):
    """簡單平均版 RSI（與 swing.py 同算法）；固定視窗，不受資料起點影響。"""
    d = [b - a for a, b in zip(cl[-n - 1:], cl[-n:])]
    up, dn = sum(x for x in d if x > 0), -sum(x for x in d if x < 0)
    return 100.0 if not dn else 100 - 100 / (1 + up / dn)


def macd_hist(cl):
    """最後三天的 MACD 柱（12/26/9）；固定用最近 58 根起算，資料起點不同也會得到同樣的值。"""
    xs, ef, es, sig, out = cl[-58:], None, None, None, []
    for x in xs:
        ef = x if ef is None else ef + (x - ef) * 2 / 13
        es = x if es is None else es + (x - es) * 2 / 27
        dif = ef - es
        sig = dif if sig is None else sig + (dif - sig) * 2 / 10
        out.append(dif - sig)
    return out[-3:]


def atr(b, t):
    return _atr(b.c[t - 20:t + 1], b.h[t - 20:t + 1], b.l[t - 20:t + 1])


def is_quiet(b, t):
    """整理型態（潛伏的價量部分；生命週期共用）。回傳 facts 或 None。"""
    c, m20, m60 = b.c[t], b.ma(t, 20), b.ma(t, 60)
    r20 = c / b.c[t - 20] - 1
    rng = lambda a, z: max(b.h[a:z]) / min(b.l[a:z]) - 1
    n10, p20 = rng(t - 9, t + 1), rng(t - 29, t - 9)
    if not (-0.08 <= r20 <= 0.12 and n10 < p20 and abs(c / m20 - 1) <= 0.05 and abs(c / m60 - 1) <= 0.10):
        return None
    up = [b.v[j] for j in range(t - 19, t + 1) if b.c[j] > b.c[j - 1]]
    dn = [b.v[j] for j in range(t - 19, t + 1) if b.c[j] < b.c[j - 1]]
    if not up or not dn or mean(up) / mean(dn) <= 1.1:
        return None
    return {"20日漲跌%": r1(r20), "10日振幅%": r1(n10), "漲跌日量比": round(mean(up) / mean(dn), 2), "離月線%": r1(c / m20 - 1)}


def box_break(b, t):
    """20 日箱型突破（生命週期共用）。回傳 (箱頂, 箱底, facts) 或 None。"""
    top, bot = max(b.h[t - 20:t]), min(b.l[t - 20:t])
    vr, rng = b.v[t] / mean(b.v[t - 20:t]), b.h[t] - b.l[t]
    if not (b.c[t] > top and top / bot - 1 <= 0.15 and vr > 1.5 and rng > 0 and (b.c[t] - b.l[t]) / rng >= 0.7
            and b.o[t] / b.c[t - 1] - 1 < 0.04):
        return None
    return top, bot, {"箱型振幅%": r1(top / bot - 1), "量比": round(vr, 2), "過箱頂%": r1(b.c[t] / top - 1)}


def accumulate(p, code, t, ctx):
    b = p.bars[code]
    i5, i20 = b.inst(t, 5), b.inst(t, 20)
    if i5 is None or i20 is None or i5 <= 0 or i20 <= 0:
        return None
    q = is_quiet(b, t)
    return q and {"kind": "整理＋法人淨買", "level": min(b.l[t - 9:t + 1]),
                  "facts": {**q, "法人20日占量%": r1(i20 / sum(b.v[t - 19:t + 1]))}}


def pullback(p, code, t, ctx):
    b = p.bars[code]
    c, m20, m60 = b.c[t], b.ma(t, 20), b.ma(t, 60)
    if not (m20 > m60 and m20 > b.ma(t - 5, 20) and m60 > b.ma(t - 5, 60) and c > b.o[t] and c > b.c[t - 1]
            and c <= 0.97 * max(b.h[t - 19:t + 1]) and mean(b.v[t - 4:t + 1]) < mean(b.v[t - 19:t + 1])):
        return None
    for kind, m in (("回測月線", m20), ("回測季線", m60)):
        if b.l[t] <= m * 1.02 and c >= m:
            return {"kind": kind, "level": m * 0.97, "facts": {"離月線%": r1(c / m20 - 1), "離季線%": r1(c / m60 - 1),
                                                                "離20日高%": r1(c / max(b.h[t - 19:t + 1]) - 1)}}
    return None


def breakout(p, code, t, ctx):
    x = box_break(p.bars[code], t)
    return x and {"kind": "20日箱突破", "level": x[0], "facts": x[2]}


def _rank(vals):
    """{代號: 百分位 0–100}（同值同名次取平均不影響門檻，直接依序）。"""
    srt = sorted(vals, key=lambda c: (vals[c], c))
    n = max(1, len(srt) - 1)
    return {c: i / n * 100 for i, c in enumerate(srt)}


def rs_table(p, t):
    """全市場相對強度：20 日 20%＋60 日 35%＋120 日 30%＋產業 15%（產業＝族群內 20 日報酬中位數的名次）。"""
    if t < 120:
        return {}
    codes = [c for c in p.pool(t) if p.bars[c].run[t] >= 121]
    if len(codes) < 50:
        return {}
    r = {n: _rank({c: p.bars[c].c[t] / p.bars[c].c[t - n] for c in codes}) for n in (20, 60, 120)}
    by = {}
    for c in codes:
        by.setdefault(p.sectors.get(c, ""), []).append(p.bars[c].c[t] / p.bars[c].c[t - 20])
    sec = _rank({g: sorted(v)[len(v) // 2] for g, v in by.items()})
    return {c: 0.20 * r[20][c] + 0.35 * r[60][c] + 0.30 * r[120][c] + 0.15 * sec[p.sectors.get(c, "")] for c in codes}


def strength(p, code, t, ctx):
    b, rs = p.bars[code], ctx.rs.get(code)
    x20, x60 = p.index_ret(t, 20), p.index_ret(t, 60)
    if rs is None or rs < 90 or x20 is None or x60 is None:
        return None
    c, m20, m60 = b.c[t], b.ma(t, 20), b.ma(t, 60)
    a20, a60 = c / b.c[t - 20] - 1 - x20, c / b.c[t - 60] - 1 - x60
    if not (a20 > 0 and a60 > 0 and c > m20 > m60 and c / m20 - 1 <= 0.10):
        return None
    dn = [(b.c[j] / b.c[j - 1] - 1, x) for j in range(t - 19, t + 1) if (x := p.index_ret(j, 1)) is not None and x < 0]
    if dn and mean([a for a, _ in dn]) <= mean([x for _, x in dn]):
        return None
    return {"kind": "強於大盤", "level": m20 * 0.97, "facts": {"強度百分位": round(rs, 1), "60日贏大盤%": r1(a60), "離月線%": r1(c / m20 - 1)}}


def inst(p, code, t, ctx):
    b = p.bars[code]
    i5, i20 = b.inst(t, 5), b.inst(t, 20)
    if i5 is None or i20 is None or i5 <= 0:
        return None
    pct = i20 / sum(b.v[t - 19:t + 1])
    days = sum(b.f[j] + b.t[j] > 0 for j in range(t - 19, t + 1))
    c, m20 = b.c[t], b.ma(t, 20)
    if pct < 0.03 or days < 12 or c / b.c[t - 20] - 1 > 0.10 or c < m20:
        return None
    if any(abs(b.t[j]) / b.v[j] >= PASSIVE_VOL and abs(b.t[j]) * b.c[j] >= PASSIVE_AMT for j in range(t - 4, t + 1)):
        return None
    if ctx.chips.get(code) in ("both_sell", "trust_out"):
        return None
    f, tr = sum(b.f[t - 19:t + 1]), sum(b.t[t - 19:t + 1])
    return {"kind": "外資投信同買" if f > 0 and tr > 0 else "投信布局" if tr > 0 else "外資布局", "level": m20 * 0.97,
            "facts": {"法人20日占量%": r1(pct), "20日買超天數": days, "20日漲跌%": r1(c / b.c[t - 20] - 1)}}


def rotation(p, code, t, ctx):
    g, b = p.sectors.get(code), p.bars[code]
    s = ctx.rot.get(g)
    if not s or t < 25:
        return None
    c, m20, r5 = b.c[t], b.ma(t, 20), b.c[t] / b.c[t - 5] - 1
    if not (-0.03 <= r5 < s["med5"] and c > m20 > b.ma(t - 5, 20) and c / m20 - 1 <= 0.08 and b.v[t] > mean(b.v[t - 20:t])):
        return None
    return {"kind": s["stage"], "level": m20 * 0.97, "facts": {"產業": g, "輪替分數": s["score"], "占比倍數": s["ratio"],
                                                              "5日漲跌%": r1(r5), "族群5日中位%": r1(s["med5"])}}


def rot_table(p, t):
    """今天算「輪替中」或「初期流入」的產業。輪替分數沿用 rotation.rotation_score，不需要有漲停股。"""
    out, by = {}, {}
    for c in p.pool(t):
        by.setdefault(p.sectors.get(c), []).append(p.bars[c].c[t] / p.bars[c].c[t - 5] - 1)
    for g, r in p.sector_flow(t).items():
        h = r["hist"]
        if len(h) < 21 or r["n"] < 5 or len(by.get(g, [])) < 3:
            continue
        base = mean(h[:-5])
        ratio = mean(h[-5:]) / base if base else 0
        early = ratio >= 1.15 and r["up"] / max(1, r["up"] + r["dn"]) > 0.5
        if r["rotOn"] or early:
            out[g] = {"stage": "輪動確認" if r["rotOn"] else "初期流入", "score": r["rot"], "ratio": round(ratio, 2),
                      "med5": sorted(by[g])[len(by[g]) // 2]}
    return out


def growth(p, code, t, ctx):
    e, b = ctx.fund.get(code), p.bars[code]
    if not e or e.get("yoy") is None or e.get("cyoy") is None or not e.get("eps") or not e.get("pe") or not e.get("q"):
        return None
    if e["yoy"] < 20 or e["yoy"] <= e["cyoy"] or (e.get("prevYoy") is not None and e["yoy"] < e["prevYoy"]):
        return None
    raw = b.c[t] / b.k[t]
    mom = (e["eps"] * 4 / e["q"]) / (raw / e["pe"]) - 1
    c, m20, m60 = b.c[t], b.ma(t, 20), b.ma(t, 60)
    if mom < 0 or c < m20 or c / m60 - 1 > 0.15:
        return None
    return {"kind": "營收加速" if e.get("prevYoy") is not None else GROWTH_ONE, "level": m20 * 0.97,
            "facts": {"營收月份": e["ym"], "單月年增%": e["yoy"], "累計年增%": e["cyoy"], "EPS動能%": r1(mom)}}


def reversal(p, code, t, ctx):
    b = p.bars[code]
    c, hi = b.c[t], max(b.h[t - 59:t + 1])
    if c > 0.8 * hi or c <= b.ma(t, 5) or b.v[t] <= mean(b.v[t - 5:t]):
        return None
    now = rsi(b.c[t - 14:t + 1])
    if now < 40 or min(rsi(b.c[j - 14:j + 1]) for j in range(t - 10, t)) >= 30:
        return None
    a, m, z = macd_hist(b.c[t - 59:t + 1])
    lo = min(b.l[t - 19:t + 1])
    if not (m < 0 and a < m < z) or min(b.l[t - 1:t + 1]) <= lo:
        return None
    return {"kind": "跌深反彈", "level": lo, "facts": {"離60日高%": r1(c / hi - 1), "RSI": round(now), "離20日低%": r1(c / lo - 1)}}


FUNCS = {"accumulate": accumulate, "pullback": pullback, "breakout": breakout, "strength": strength, "inst": inst,
         "rotation": rotation, "growth": growth, "reversal": reversal}


class Ctx:
    """一天共用的橫斷面資料：相對強度、產業輪動、法人分類（chips.py）、當時已知的基本面。"""

    def __init__(self, p, t, fund=None, only=None):
        from .. import chips
        want = lambda k: only is None or k in only
        self.rs = rs_table(p, t) if want("strength") else {}
        self.rot = rot_table(p, t) if want("rotation") and t >= 25 else {}
        self.chips = {r["c"]: r["kind"] for r in chips.classify(p.snaps[max(0, t - 10):t + 1], min(t, 10))} if want("inst") else {}
        self.fund = fund or {}
