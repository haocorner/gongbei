"""第九種：股票生命週期。逐日往前推的狀態機，狀態存檔（engine.py），不是每天重新判斷。

階段：潛伏 → 發動 → 主升 → 高檔震盪 → 衰退 → 結束追蹤。
同一天重跑要從前一個交易日的狀態重新推，結果才會一樣；已在同一階段不會重複觸發轉換。
狀態裡的價格（px、startPx、hi、lo、box）在記憶體裡是還原價，存檔時換成當天原始價。
"""
from .panel import MIN_RUN, mean
from .rules import box_break, is_quiet

STAGES = ("潛伏", "發動", "主升", "高檔震盪", "衰退")
PRICE_KEYS = ("px", "startPx", "hi", "lo", "box")
FAKE_DAYS = 3        # 突破後幾天內跌回箱頂算假突破
MAIN_DAYS = 5        # 發動至少幾天才可能轉主升
STALL_DAYS = 20      # 發動後這麼多天沒有轉主升，退回潛伏
QUIET_DAYS = 40      # 潛伏最多追這麼多天
QUIET_FAIL = 0.88    # 潛伏跌破季線這個比例才算失敗。第一次跑用 0.93，但進入條件是季線 10% 內，會隔天就判失敗，2026-12-29 改成比進入條件寬
END_DAYS = 20        # 衰退滿這麼多天結束追蹤
HOT_DEV = 0.15       # 離月線超過這個比例算過熱
MISS_DAYS = 30       # 連續沒成交超過這個天數就不追了
HIST = 10


def launch(b, t):
    """發動：20 日箱型突破，或帶量過 20 日高且站上季線、離月線 12% 內。回傳 (關鍵價, 原因) 或 None。"""
    x = box_break(b, t)
    if x:
        return x[0], f"突破 20 日箱頂、量比 {x[2]['量比']}"
    top, vr = max(b.h[t - 20:t]), b.v[t] / mean(b.v[t - 20:t])
    if b.c[t] > top and vr > 1.5 and b.c[t] > b.ma(t, 60) and b.c[t] / b.ma(t, 20) - 1 <= 0.12:
        return top, f"帶量過 20 日高、量比 {vr:.2f}"
    return None


def decide(b, t, stage, days, box=None, px=None):
    """回傳 (新階段, 原因, 關鍵價) 或 None（維持不變）。days：在目前階段已過幾個交易日。新階段 None＝結束追蹤。"""
    c, m20, m60 = b.c[t], b.ma(t, 20), b.ma(t, 60)
    dev, rng = c / m20 - 1, b.h[t] - b.l[t]
    i5 = b.inst(t, 5)
    if stage in (None, "潛伏", "衰退"):
        go = launch(b, t)
        if go:
            return "發動", go[1], go[0]
    if stage == "潛伏":
        if c < m60 * QUIET_FAIL:
            return "衰退", "跌破季線 12%", None
        if days >= QUIET_DAYS and not is_quiet(b, t):
            return None, f"潛伏 {QUIET_DAYS} 天沒有發動", None
        return None
    if stage == "發動":
        if days <= FAKE_DAYS and box and c < box:
            return "潛伏", "假突破：跌回突破價下", None
        if c < m20 * 0.97:
            return "衰退", "發動後跌破月線 3%", None
        if days >= MAIN_DAYS and m20 > m60 and c > m20 and px and c >= px:
            return "主升", "月線 > 季線且守在發動價上", None
        if days >= STALL_DAYS:
            return "潛伏", f"發動 {STALL_DAYS} 天沒有延續", None
        return None
    if stage in ("主升", "高檔震盪"):
        if c < m60:
            return "衰退", "跌破季線", None
        if c < m20 * 0.97 and (stage == "高檔震盪" or i5 is None or i5 < 0):
            return "衰退", "跌破月線 3%" + ("且法人 5 日賣超" if i5 is not None and i5 < 0 else ""), None
    if stage == "主升":
        if dev > HOT_DEV:
            return "高檔震盪", f"離月線 {dev * 100:.0f}% 過熱", None
        if rng > 0 and b.v[t] > 3 * mean(b.v[t - 20:t]) and (c - b.l[t]) / rng < 0.4:
            return "高檔震盪", "爆量收在當日低檔", None
        return None
    if stage == "高檔震盪":
        if days >= 5 and dev <= HOT_DEV and c > m20 and c >= 0.98 * max(b.c[t - 19:t + 1]):
            return "主升", "過熱消化後再接近 20 日高", None
        return None
    if stage == "衰退" and days < END_DAYS:
        return None
    if stage is None:
        i20 = b.inst(t, 20)
        if is_quiet(b, t) and (i20 is None or i20 > 0):
            return "潛伏", "價量整理" + ("、法人 20 日淨買" if i20 else "（法人資料不足）"), None
        if m20 > m60 and m20 > b.ma(t - 5, 20) and m60 > b.ma(t - 5, 60) and dev <= HOT_DEV and c >= 0.97 * max(b.h[t - 59:t + 1]):
            return "主升", "均線多頭且接近 60 日高", None
        return None
    return None, f"衰退滿 {END_DAYS} 天", None


def step(p, states, t, hits=None):
    """把所有股票往前推一天（就地修改 states）。hits：{代號: [當天命中的策略]}。回傳當天的轉換 [{code, from, to, why}]。"""
    hits, events, day = hits or {}, [], p.dates[t]
    for code in sorted(set(p.pool(t)) | set(states)):
        b, s = p.bars.get(code), states.get(code)
        if b is None or b.c[t] is None:
            if s:
                s["miss"] = s.get("miss", 0) + 1
                if s["miss"] > MISS_DAYS:
                    del states[code]
            continue
        if b.run[t] < MIN_RUN:       # 停牌、減資後重新累積：舊狀態的價格位置已經沒有意義
            if s:
                del states[code]
            continue
        c = b.c[t]
        if s:
            s.pop("miss", None)
            s["days"] += 1
            s["hi"], s["lo"] = max(s["hi"], c), min(s["lo"], c)
            s["dd"] = round(min(s["dd"], (c / s["hi"] - 1) * 100), 1)
        d = decide(b, t, s["stage"] if s else None, s["days"] if s else 0, s and s.get("box"), s and s["px"])
        if d:
            new, why, box = d
            old = s["stage"] if s else None
            if new is None:
                events.append({"code": code, "from": old, "to": None, "why": why})
                del states[code]
                continue
            if s is None or (old == "衰退" and new == "發動"):   # 新的一輪：漲幅、回撤重新起算
                s = states[code] = {"start": day, "startPx": c, "hi": c, "lo": c, "dd": 0.0, "tags": [], "fake": (s or {}).get("fake", 0),
                                    "hist": (s or {}).get("hist", [])}
            s.update(stage=new, since=day, days=0, why=why, px=c, box=box if box else (s.get("box") if new == "主升" else None))
            s["fake"] += why.startswith("假突破")
            s["hist"] = (s["hist"] + [[day, new, why]])[-HIST:]
            events.append({"code": code, "from": old, "to": new, "why": why})
        if s:
            for k in hits.get(code, []):
                if k not in s["tags"]:
                    s["tags"].append(k)
    return events


def rescale(states, p, t, to_raw):
    """還原價 ↔ 第 t 天原始價。"""
    out = {}
    for code, s in states.items():
        b = p.bars.get(code)
        k = b.k[t] if b else 1.0
        f = 1 / k if to_raw else k
        out[code] = {**s, **{x: round(s[x] * f, 4) for x in PRICE_KEYS if s.get(x) is not None}, "tags": list(s["tags"]), "hist": list(s["hist"])}
    return out
