"""每個策略各一個模擬倉（2026-12-29 使用者要求）。純紙上計算：不下單、不通知，也不動原本的當沖模擬帳戶（paper.py）。

各策略的買法不同，金額、檔數在 config.json 的 strategy_accounts，隨時可改（只影響之後的新單）：
  布局型（主力潛伏、法人布局、產業輪動、營收獲利成長）：分兩次各買一半；停損、2 倍停損距離停利、最多抱 40 個交易日
  順勢型（多頭回檔、箱型突破、相對強度）：一次買足；不設停利，停損隨最高收盤往上移；箱型突破收盤跌回箱頂下，隔天開盤出
  逆勢型（超跌反轉）：一次買足；停損、停利、最多抱 10 個交易日
  生命週期不買賣，沒有帳戶。
這些數字和下面的規則都在 2026-12-29 跑回測之前定好，是起始設定，還沒有驗證。

2026-12-29 使用者拍板：多頭回檔、相對強度的上限 20 萬改成 12 萬（config.json）。停損距離多半接近 10%，1% 風險上限會壓到 10 萬左右，
  原本的 20 萬幾乎買不到；1% 風險上限不變。
每檔買多少：在區間內由「分數」和「停損距離」各決定一半（分數 50→90、停損距離 10%→4% 對應區間下限→上限），
  再限制碰到停損最多虧帳戶的 1%（跳空可能超過）。股數用訊號當天收盤價換算，零股照算。
第二次買（轉強確認）：第一次買進後 10 個交易日內，收盤站上「訊號日（含）前 10 日最高價」且高於第一次買價 → 隔天開盤買；
  隔天開盤漲停或比收盤高 3% 以上不追，條件還在就再等下一天。10 天內沒確認就維持一半。
資金：前一天收盤後的現金才能用，當天賣掉的錢和空出來的檔數隔天才算；先保留還沒買的另一半。
  訊號比空位多時分數高的先買，同分看 20 日均成交值，再同分看代號。下了單沒買到，那個位子當天就空著。
成交：同一天停損先於停利、跳空用開盤價、漲停買不到、整天鎖跌停賣不掉，跟共用回測一樣。
成本：手續費 0.1425%×0.6，整股和零股各一張單、每張最低 20 元；證交稅 0.3%。股利視為再投入。
買不到那麼多（兩個都是假設，跑之前定好）：每檔總金額不超過 20 日均成交值的 1%；
  單邊滑價 = 0.05% 與「2.5% × √(這張單占日均成交值的比例)」取大的，例如占 1% 時是 0.25%。
策略本身的勝率和每筆報酬用 per_signal 算：每個買得到的訊號都算一筆、只看百分比，跟本金、檔數、零股都無關。
"""
from ..review import REVIEW_DEFAULT as COSTS
from .backtest import entry
from .panel import mean
from .score import ramp

TAX = 0.003              # 現股波段；當沖減半稅率不適用
SECOND_DAYS, SECOND_LOOK, SECOND_GAP = 10, 10, 0.03
STYLE = {"build": {"stages": 2, "target": True, "trail": False, "hold": 40},
         "trend": {"stages": 1, "target": False, "trail": True, "hold": None},
         "counter": {"stages": 1, "target": True, "trail": False, "hold": 10},
         "uniform": {"stages": 1, "target": True, "trail": False, "hold": 20}}   # 對照：共用回測的統一進出場
GROUP = {"accumulate": "build", "inst": "build", "rotation": "build", "growth": "build",
         "pullback": "trend", "breakout": "trend", "strength": "trend", "reversal": "counter"}
GROUP_NAME = {"build": "慢慢布局", "trend": "順勢進場", "counter": "逆勢搶反彈"}
SIZE = {"build": {"min": 50_000, "max": 120_000, "positions": 10}, "trend": {"min": 80_000, "max": 200_000, "positions": 6},
        "counter": {"min": 30_000, "max": 60_000, "positions": 6}}
CAPITAL, RISK = 1_000_000, 0.01
ADV_CAP, IMPACT = 0.01, 0.025      # 每檔最多占日均成交值；衝擊成本係數（假設）
PRICE = ("en", "stop", "target", "peak", "box", "confirm", "last")   # 還原價欄位，存檔時換成當天原始價


def settings(cfg, name):
    """一個策略的買法：預設值加上 config.json 的 strategy_accounts。"""
    sa = (cfg or {}).get("strategy_accounts") or {}
    g = GROUP[name]
    s = {**STYLE[g], **SIZE[g], "group": g, "capital": sa.get("capital", CAPITAL), "risk": sa.get("risk_pct", RISK * 100) / 100,
         "box": name == "breakout", "mode": "range", "limit": True, **(sa.get(name) or {})}
    if not 0 < s["min"] <= s["max"] or s["positions"] < 1 or s["capital"] <= 0:
        raise ValueError(f"strategy_accounts.{name} 設定不合理：{s['min']}～{s['max']}、{s['positions']} 檔")
    return s


def new(play):
    return {"cash": float(play["capital"]), "capital": play["capital"], "pos": {}, "closed": [], "equity": [], "fees": 0.0, "slip": 0.0, "turnover": 0.0, "orders": 0, "limited": 0,
            "skip": {"檔數已滿": 0, "現金不夠": 0, "沒買到": 0, "已經持有": 0}}


def fee(amount, shares):
    """整股、零股分開下單，各自最低 20 元。"""
    out, lot = 0.0, shares // 1000 * 1000
    for n in (lot, shares - lot):
        if n > 0:
            out += max(COSTS["min_fee"], amount * n / shares * COSTS["fee_rate"] * COSTS["fee_discount"])
    return out


def amount_for(sig, dist, play, equity):
    """這一檔打算買的總金額（元）。mode：range＝區間、min／mid／max＝固定買下限／中間／上限。"""
    lo, hi = play["min"], play["max"]
    if play["mode"] == "range":
        s = ramp(sig.get("score"), 50, 90)
        f = 0.5 * (0.5 if s is None else s) + 0.5 * ramp(dist, 0.10, 0.04)
        x = lo + (hi - lo) * f
    else:
        x = {"min": lo, "mid": (lo + hi) / 2, "max": hi}[play["mode"]]
    return min(x, equity * play["risk"] / dist)


def adv(b, t):
    """第 t 天以前 20 個交易日的平均成交值。"""
    return mean([x or 0 for x in b.val[max(0, t - 20):t]] or [0])


def slip(b, t, amt, play):
    """單邊滑價比例。"""
    base, d = COSTS["slippage_rate"] / 2, adv(b, t)
    return max(base, IMPACT * (amt / d) ** 0.5) if play.get("limit") and d else base


def _buy(a, b, t, shares, play):
    """用第 t 天開盤價買 shares 股。回傳花掉的錢。"""
    raw = b.o[t] / b.k[t]
    amt = raw * shares
    f = fee(amt, shares)
    s = amt * slip(b, t, amt, play)
    a["fees"] += f
    a["slip"] += s
    a["turnover"] += amt
    cost = amt + s + f
    a["cash"] -= cost
    return cost


def _sell(a, p, code, t, px, why, play):
    s, b = a["pos"].pop(code), p.bars[code]
    amt = s["units"] * px
    f = fee(amt, max(1, round(s["units"] * b.k[t])))
    z = amt * slip(b, t, amt, play)
    a["fees"] += f
    a["slip"] += z
    a["turnover"] += amt
    got = amt * (1 - TAX) - z - f
    a["cash"] += got
    a["closed"].append({"code": code, "name": b.name, "in": s["in"], "out": p.dates[t], "cost": round(s["cost"]), "net": round(got - s["cost"]),
                        "pct": round((got / s["cost"] - 1) * 100, 2), "why": why, "full": s["stage"] >= s["stages"], "single": bool(s.get("single")), "score": s.get("score")})


def step(p, a, play, t, signals, rank=None):
    """推進到第 t 天收盤。signals：第 t−1 天收盤後的訊號（原始價）。rank：排序用的函式（回測比較用），預設分數高的先。"""
    prev = a["equity"][-1][1] if a["equity"] else a["cash"]
    held = set(a["pos"])                             # 開盤前手上的檔數；今天賣掉的位子明天才空出來
    cash0 = a["cash"]
    # 1. 開盤：前一天收盤決定要出的
    for code in [c for c, s in a["pos"].items() if s.get("exit")]:
        b = p.bars.get(code)
        if b and b.c[t] is not None and not b.locked_dn[t]:
            _sell(a, p, code, t, b.o[t], a["pos"][code]["exit"], play)
    # 2. 開盤：第二次買
    reserve = 0.0
    for code, s in a["pos"].items():
        if s["stage"] >= s["stages"] or s.get("exit"):
            continue
        b = p.bars.get(code)
        if s.pop("add", False) and b and b.c[t] is not None and not b.locked_up[t] and b.o[t] <= s["last"] * (1 + SECOND_GAP) and b.o[t] > s["stop"]:
            loss1 = s["units"] * max(0.0, s["en"] - s["stop"])                                  # 加碼後兩筆合計也不能超過風險上限
            room = max(0.0, prev * play["risk"] - loss1) / (1 - s["stop"] / b.o[t])
            n = int(min(s["half"], room, cash0 * 0.995) / (b.o[t] / b.k[t]))
            if n > 0:
                cost = _buy(a, b, t, n, play)
                cash0 -= cost
                u = n / b.k[t]
                s.update(en=(s["en"] * s["units"] + b.o[t] * u) / (s["units"] + u), units=s["units"] + u, cost=s["cost"] + cost)
            s["stage"] = s["stages"]
        else:
            reserve += s["half"]
    # 3. 開盤：新訊號
    room = play["positions"] - len(held)
    free = cash0 - reserve
    todo = []
    for g in signals:
        b = p.bars.get(g["code"])
        if g["code"] in held:
            a["skip"]["已經持有"] += 1
        elif b is not None and b.c[t - 1] is not None:
            todo.append(g)
    liq = lambda g: -adv(p.bars[g["code"]], t)
    todo.sort(key=rank or (lambda g: (-(g["score"] if g.get("score") is not None else -1), liq(g), g["code"])))
    for g in todo:
        if room <= 0:
            a["skip"]["檔數已滿"] += 1
            continue
        b, dist = p.bars[g["code"]], 1 - g["stop"] / g["close"]
        want = amount_for(g, dist, play, prev)
        full = want
        want = want if want * 1.04 <= free else free / 1.04      # 預留跳空 3% 和手續費
        if want < min(play["min"], prev * play["risk"] / dist) * 0.999:
            a["skip"]["現金不夠"] += 1
            continue
        cap = ADV_CAP * adv(b, t) if play.get("limit") else want
        a["orders"] += 1
        if cap < want:
            a["limited"] += 1
            want = cap
        first = want / play["stages"]
        n = max(1, int(first / g["close"]))                      # 股價再高也至少買 1 股
        if n * g["close"] * 1.04 > free:
            a["skip"]["現金不夠"] += 1
            continue
        room -= 1
        free -= want * 1.04
        k = b.k[t - 1]
        px = {x: g[x] * k for x in ("stop", "target", "entryMax")}
        if entry(b, t - 1, px)[0] is None:
            a["skip"]["沒買到"] += 1
            continue
        cost = _buy(a, b, t, n, play)
        a["pos"][g["code"]] = {"in": p.dates[t], "units": n / b.k[t], "cost": cost, "en": b.o[t], "last": b.o[t], "days": 0, "stage": 1, "stages": play["stages"],
                               "half": want - first, "stop": px["stop"], "dist": dist, "target": px["target"] if play["target"] else None,
                               "peak": g["close"] * k, "trail": play["trail"], "hold": play["hold"], "score": g.get("score"),
                               "box": g["level"] * k if play["box"] and g.get("level") else None,
                               "confirm": max(x for x in b.h[max(0, t - SECOND_LOOK):t] if x is not None) if play["stages"] > 1 else None}
    # 4. 盤中停損、停利；收盤更新
    for code in list(a["pos"]):
        s, b = a["pos"][code], p.bars.get(code)
        if b is None or b.c[t] is None:
            continue
        s["days"] += 1
        o, h, lo, c, today = b.o[t], b.h[t], b.l[t], b.c[t], s["in"] == p.dates[t]
        s["last"] = c
        if b.locked_dn[t]:
            continue
        if not today and o <= s["stop"]:
            _sell(a, p, code, t, o, "停損（跳空）", play)
        elif lo <= s["stop"]:
            _sell(a, p, code, t, s["stop"], "移動停損" if s["trail"] and s["stop"] > s["en"] * (1 - s["dist"]) * 1.001 else "停損", play)
        elif s["target"] and not today and o >= s["target"]:
            _sell(a, p, code, t, o, "停利（跳空）", play)
        elif s["target"] and h >= s["target"]:
            _sell(a, p, code, t, s["target"], "停利", play)
        elif s["hold"] and s["days"] >= s["hold"]:
            _sell(a, p, code, t, c, "到期", play)
        else:
            s["peak"] = max(s["peak"], c)
            if s["trail"]:
                s["stop"] = max(s["stop"], s["peak"] * (1 - s["dist"]))
            if s.get("box") and c < s["box"]:
                s["exit"] = "跌回箱內"
            if s["stage"] < s["stages"]:
                if s["days"] > SECOND_DAYS:
                    s["stage"], s["half"] = s["stages"], 0.0      # 逾期不補，保留的錢放回去
                    s["single"] = True
                elif c > s["confirm"] and c > s["en"]:
                    s["add"] = True
    val = sum(s["units"] * s["last"] for s in a["pos"].values())
    a["equity"].append([p.dates[t], round(a["cash"] + val, 2), round(val, 2)])


def per_signal(p, sig, t, play):
    """第 t 天的一個訊號單獨照這個買法做一次，只看百分比（扣來回 0.571%）。回傳 None（沒買到或還沒開盤）或
    {pct, end, open, full, why}；還沒賣掉的照最後收盤價計，open＝True。"""
    play = {**play, "capital": 1e12, "min": 1e9, "max": 1e9, "mode": "min", "positions": 1, "risk": 1.0, "limit": False}
    a = new(play)
    for j in range(t + 1, p.T):
        step(p, a, play, j, [sig] if j == t + 1 else [])
        if a["closed"]:
            r = a["closed"][0]
            return {"pct": r["pct"], "end": j, "open": False, "full": r["full"] and not r["single"], "why": r["why"]}
        if not a["pos"]:
            return None
    if not a["pos"]:
        return None
    s = next(iter(a["pos"].values()))
    out = s["units"] * s["last"] * (1 - TAX - COSTS["slippage_rate"] / 2 - COSTS["fee_rate"] * COSTS["fee_discount"])
    return {"pct": round((out / s["cost"] - 1) * 100, 2), "end": p.T - 1, "open": True, "full": s["stage"] >= s["stages"] and not s.get("single"), "why": "持有中"}


def rescale(a, p, t, to_raw):
    """帳戶在還原價 ↔ 第 t 天原始價之間換算（存檔用原始價）。"""
    pos = {}
    for code, s in a["pos"].items():
        k = p.bars[code].k[t] if code in p.bars else 1.0
        f = 1 / k if to_raw else k
        pos[code] = {**s, **{x: round(s[x] * f, 6) for x in PRICE if s.get(x) is not None}, "units": round(s["units"] / f, 6)}
    return {**a, "pos": pos, "closed": list(a["closed"]), "equity": [list(x) for x in a["equity"]], "skip": dict(a["skip"])}


def advance(p, doc, prev_doc, sig_of, cfg):
    """每日更新：把各策略的模擬倉推到最後一天。doc／prev_doc：存檔（原始價）；sig_of(日期) → 那天的訊號（開盤後補算的回空）。
    回傳 (今天的存檔, 前一個交易日的存檔)。同一天重跑從 prev_doc 重推，結果一樣。"""
    T, today = p.T - 1, p.dates[-1]
    if doc and doc["date"] > today:
        raise ValueError(f"模擬倉已推到 {doc['date']}，比資料日 {today} 新")
    src = prev_doc if doc and doc["date"] == today else doc
    if doc and doc["date"] == today and not prev_doc:
        return doc, None                         # 第一天：帳戶剛開，沒有東西可以推
    if src and src["date"] not in p.dates:
        raise ValueError(f"模擬倉停在 {src['date']}，超出快照範圍，接不上")
    if not src:
        return {"date": today, "start": today, "accounts": {k: new(settings(cfg, k)) for k in GROUP}}, None
    i = p.dates.index(src["date"])
    acc = {k: rescale(a, p, i, False) for k, a in src["accounts"].items()}
    keep = src
    for t in range(i + 1, T + 1):
        if t == T:
            keep = {**src, "date": p.dates[T - 1], "accounts": {k: rescale(a, p, T - 1, True) for k, a in acc.items()}}
            acc = {k: rescale(a, p, T - 1, False) for k, a in keep["accounts"].items()}   # 從存檔值接下去，重跑才會完全一樣
        sig = sig_of(p.dates[t - 1])
        for k, a in acc.items():
            step(p, a, settings(cfg, k), t, [s for s in sig if s["strategy"] == k])
    return {**src, "date": today, "accounts": {k: rescale(a, p, T, True) for k, a in acc.items()}}, keep


def summary(a):
    """帳戶成績。沒結束的部位照最後收盤價計入權益。"""
    eq = [a["capital"], *(x[1] for x in a["equity"])]
    peak, dd = eq[0], 0.0
    for x in eq:
        peak = max(peak, x)
        dd = min(dd, x / peak - 1)
    n = [r["net"] for r in a["closed"]]
    w, l = [x for x in n if x > 0], [x for x in n if x <= 0]
    return {"ret": round((eq[-1] / a["capital"] - 1) * 100, 2), "equity": round(eq[-1]),
            "openPct": round(sum(s["units"] * s["last"] - s["cost"] for s in a["pos"].values()) / a["capital"] * 100, 2), "maxDD": round(dd * 100, 2), "closed": len(n), "open": len(a["pos"]),
            "win": round(len(w) / len(n) * 100) if n else None, "pf": round(sum(w) / -sum(l), 2) if l and sum(l) < 0 else None,
            "avgNet": round(mean(n)) if n else None, "avgCost": round(mean([r["cost"] for r in a["closed"]])) if n else None,
            "fees": round(a["fees"]), "slip": round(a["slip"]), "costPct": round((a["fees"] + a["slip"]) / a["turnover"] * 100, 3) if a["turnover"] else None,
            "limited": a["limited"], "orders": a["orders"], "use": round(mean([x[2] / x[1] for x in a["equity"]]) * 100) if a["equity"] else 0, "skip": a["skip"]}
