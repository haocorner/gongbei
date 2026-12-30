"""波段推薦績效追蹤：每天存當日 AI 前5 與各產業前2，追蹤入選後 5/10/20 日報酬。"""
import json
import os

from . import store

PATH = os.path.join("data", "swing_hist.json")


def _load():
    return store.load_json(PATH, {})


def record(sw):
    """把今日波段名單存檔（同日覆蓋），回傳歷史 dict。"""
    if not sw or not sw.get("date"):
        return _load()
    hist = _load()
    codes = [i["code"] for i in (sw.get("ai") or {}).get("items", [])]
    items = (sw.get("ai") or {}).get("items", [])
    # 短中長計畫影子追蹤（2026-12-25）：只記錄「可進」計畫，隔日後以 20/60/120 日報酬對照，不下單
    # 2026-12-26 均線出場影子：計畫記錄擴到全部展示條目（產業前2+AI前5+AI分類前2，去重），
    # 只擴影子記錄範圍不改選股；主題未通過（pass=false）不記。AI前5的 ai/close/ema/dir 口徑不變。
    shown, seen = [], set()
    for i in items + [x for g in sw.get("groups") or [] for x in g.get("items") or []] + \
            [x for c in (sw.get("ai") or {}).get("cats") or [] for x in c.get("items") or []]:
        if i["code"] not in seen:
            seen.add(i["code"]); shown.append(i)
    plan_recs = [{"code": i["code"], "horizon": pl["horizon"], "entry": i["close"],
                  "stop": pl.get("stop"), "target1": pl.get("target1")}
                 for i in shown for pl in (i.get("plans") or []) if pl.get("state") == "可進"]
    ema_recs = [{"code": i["code"], "entry": i["close"]} for i in items
                if (i.get("ema") or {}).get("signal")]
    # 法人價量方向分影子（2026-12-25）：記錄方向分/分類，perf 以事件去重（同檔同方向連續只算首日）
    dir_recs = [{"code": i["code"], "entry": i["close"], "score": (i.get("instpv") or {}).get("score"),
                 "kind": (i.get("instpv") or {}).get("kind")}
                for i in items if i.get("instpv") and not i["instpv"].get("missing")]
    hist[sw["date"]] = {"ai": codes, "close": {i["code"]: i["close"] for i in items},
                        "plans": plan_recs, "ema": ema_recs, "dir": dir_recs}
    hist = dict(sorted(hist.items())[-120:])
    os.makedirs("data", exist_ok=True)
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False)
    return hist



# 均線出場影子對照（2026-12-26 使用者同意，老王「破5日減半、破10日全出」vs 現行移動停利）
# 同一批短列「可進」事件（同檔連續日去重只算首日）、同進場價/同計畫停損/同20日上限/同成本0.571%，只差出場：
#   maExit：收盤破MA5先賣一半、破MA10賣剩餘（同日雙破全出）
#   trail ：現行短列移動停利「守MA10或高點-2ATR」全出（高點用進場後最高收盤、ATR用進場日14日ATR）
# 只記錄對照、不改選股/計分/推播。配對完成（兩組都出場）才計 PF/回吐，未完成計 open 不灌水。
# 回吐 = 持有期最高未實現% - 實現淨報酬%（抱到吐回多少，越小越好）。
# 2026-12-30 追加 ATR 移動出場 A/B（Chandelier k=2.5/3.0，見 _exit_sim）：
# 同一批短列可進事件四種出場配對（現行移停/均線/Ch2.5/Ch3.0），只記錄不改選股/推播/計分；
# 配對 n>=30 且 PF 與回吐同時優於現行移停，才談套用到波段計畫。
COST = 0.571
MAX_HOLD = 20


def _series(snaps, code):
    """[(snap_idx, close, high, low)] 舊→新，只收有收盤價的日子。"""
    out = []
    for i, sn in enumerate(snaps):
        q = (sn.get("quotes") or {}).get(code) or {}
        if q.get("close"):
            out.append((i, q["close"], q.get("high") or q["close"], q.get("low") or q["close"]))
    return out


def _atr14(ser, upto, n=14):
    trs = []
    for j in range(1, upto + 1):
        _, c, h, l = ser[j]
        pc = ser[j - 1][1]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs[-n:]) / len(trs[-n:]) if trs else None


def _exit_sim(ser, start, entry, stop, mode):
    """start=進場日在 ser 的位置。回傳 {ret, giveback, hold, reason}；20日內未出場且資料未滿20日回 None（open）。"""
    if not entry or start is None or start >= len(ser):
        return None
    atr = _atr14(ser, start) or entry * 0.02
    # ATR 移動出場影子（2026-12-30 使用者拍板，Chandelier 概念自行實作）：
    # 停損掛進場後最高價 − k×ATR22（進場日 ATR 固定），只上移不下移；k 預先固定 2.5/3.0 兩組不事後挑。
    ch_k = {"ch25": 2.5, "ch30": 3.0}.get(mode)
    ch_atr = (_atr14(ser, start, 22) or entry * 0.02) if ch_k else None
    peak, peak_hi, half_ret, half_day = entry, entry, None, None
    last = min(start + MAX_HOLD, len(ser) - 1)
    for j in range(start + 1, last + 1):
        c = ser[j][1]
        peak = max(peak, c)               # 回吐口徑四組一致（最高收盤）
        peak_hi = max(peak_hi, ser[j][2])  # Chandelier 停損掛最高價
        if ch_k and ser[j][2] == ser[j][3] == c and c / ser[j - 1][1] - 1 <= -0.094:
            if j < last:
                continue          # 鎖跌停賣不掉，不假設停損價成交，順延下一日
            # 已到持有上限仍鎖死：以收盤計並在 reason 標明（下方 reason 會是 time，屬上限近似）
        ma5 = sum(x[1] for x in ser[j - 4:j + 1]) / 5 if j >= 4 else None
        ma10 = sum(x[1] for x in ser[j - 9:j + 1]) / 10 if j >= 9 else None
        reason = None
        if stop and c <= stop:
            reason = "stop"
        elif mode == "ma":
            if ma10 and c < ma10:
                reason = "ma10"
            elif ma5 and c < ma5 and half_ret is None:
                half_ret, half_day = (c / entry - 1) * 100, j - start
                continue
        elif mode == "trail":
            if (ma10 and c < ma10) or c <= peak - 2 * atr:
                reason = "trail"
        elif ch_k:
            if c <= peak_hi - ch_k * ch_atr:
                reason = mode
        if reason or j == start + MAX_HOLD:
            ret = (c / entry - 1) * 100
            if half_ret is not None:
                ret = 0.5 * half_ret + 0.5 * ret
            ret -= COST
            return {"ret": round(ret, 2), "giveback": round((peak / entry - 1) * 100 - ret, 2),
                    "hold": j - start, "reason": reason or "time",
                    "halfDay": half_day}
    return None


def _agg_exit(rows):
    if not rows:
        return {"n": 0, "avg": None, "win": None, "pf": None, "payoff": None,
                "maxLoss": None, "giveback": None, "hold": None}
    rets = [r["ret"] for r in rows]
    gain = sum(r for r in rets if r > 0)
    loss = -sum(r for r in rets if r < 0)
    return {"n": len(rows), "avg": round(sum(rets) / len(rets), 2),
            "win": round(sum(r > 0 for r in rets) / len(rets) * 100),
            "pf": round(gain / loss, 2) if loss else None,
            "payoff": round((gain / sum(r > 0 for r in rets)) / (loss / sum(r < 0 for r in rets)), 2)
                      if gain and loss else None,
            "maxLoss": round(min(rets), 2),
            "giveback": round(sum(r["giveback"] for r in rows) / len(rows), 2),
            "hold": round(sum(r["hold"] for r in rows) / len(rows), 1)}


def ma_exit_perf(hist, snaps):
    """短列可進事件去重後，maExit vs trail 配對對照。"""
    pos = {s["date"]: i for i, s in enumerate(snaps)}
    events, prev = [], set()
    for d in sorted(hist):
        cur = {r["code"] for r in hist[d].get("plans") or [] if r.get("horizon") == "short"}
        for r in hist[d].get("plans") or []:
            if r.get("horizon") == "short" and r["code"] not in prev:
                events.append((d, r))
        prev = cur
    ma_rows, tr_rows, ch25_rows, ch30_rows, open_n = [], [], [], [], 0
    cache = {}
    for d, r in events:
        i = pos.get(d)
        if i is None or not r.get("entry"):
            continue
        ser = cache.setdefault(r["code"], _series(snaps, r["code"]))
        start = next((j for j, x in enumerate(ser) if x[0] == i), None)
        if start is None:
            continue
        a = _exit_sim(ser, start, r["entry"], r.get("stop"), "ma")
        b = _exit_sim(ser, start, r["entry"], r.get("stop"), "trail")
        c25 = _exit_sim(ser, start, r["entry"], r.get("stop"), "ch25")
        c30 = _exit_sim(ser, start, r["entry"], r.get("stop"), "ch30")
        if a and b and c25 and c30:   # 四種出場同事件配對完成才計，不灌水
            ma_rows.append(a); tr_rows.append(b)
            ch25_rows.append(c25); ch30_rows.append(c30)
        else:
            open_n += 1
    return {"events": len(events), "open": open_n,
            "maExit": _agg_exit(ma_rows), "trail": _agg_exit(tr_rows),
            "ch25": _agg_exit(ch25_rows), "ch30": _agg_exit(ch30_rows)}


def _stat(rets):
    return {"n": len(rets), "avg": round(sum(rets) / len(rets), 2) if rets else None,
            "win": round(sum(r > 0 for r in rets) / len(rets) * 100) if rets else None}


def perf(hist, snaps):
    """snaps 為舊→新快照；算 AI 前5（未扣成本）、計畫、EMA、法人方向分（扣來回成本）入選後 N 個交易日的平均報酬（%）。"""
    pos = {s["date"]: i for i, s in enumerate(snaps)}

    def fwd(events, n, cost=COST):
        """events：[(日期, 代號, 進場價, 分組)] → {分組: [報酬]}；還沒滿 N 日的不算。"""
        out = {}
        for d, code, entry, kind in events:
            i = pos.get(d)
            if i is None or i + n >= len(snaps) or not entry:
                continue
            q = snaps[i + n]["quotes"].get(code)
            if q:
                out.setdefault(kind, []).append((q["close"] / entry - 1) * 100 - cost)
        return out

    def recs(key):
        return [(d, r["code"], r.get("entry"), None) for d, rec in hist.items() for r in rec.get(key) or []]
    ai = [(d, c, px, None) for d, rec in hist.items() for c, px in (rec.get("close") or {}).items()]
    # 方向分以事件去重：同檔同分類在連續記錄日重複出現只算第一次，避免 n 灌水
    events, prev = [], set()
    for d in sorted(hist):
        rows = hist[d].get("dir") or []
        events += [(d, r["code"], r.get("entry"), r.get("kind") or "中性") for r in rows if (r["code"], r.get("kind")) not in prev]
        prev = {(r["code"], r.get("kind")) for r in rows}
    return {**{f"d{n}": _stat(fwd(ai, n, 0).get(None, [])) for n in (5, 10, 20)}, "days": len(hist),
            "plans": {f"d{n}": _stat(fwd(recs("plans"), n).get(None, [])) for n in (20, 60, 120)},
            "ema": {f"d{n}": _stat(fwd(recs("ema"), n).get(None, [])) for n in (5, 10, 20)},
            "dir": {f"d{n}": {k: _stat(v) for k, v in fwd(events, n).items()} for n in (20, 60)},
            "dirEvents": len(events), "maExit": ma_exit_perf(hist, snaps)}
