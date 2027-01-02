"""跌深好股：公司賺錢、營收在成長，但股價跌過頭的股票，分階段列出來並算好進場價（2026-12-29 使用者要求）。

使用者的話：「針對跌深反彈的好股去做選擇，才不會等到轉行情後少了一大段」「績效、營收、訂單沒問題，都跌過頭，但不知道要哪邊進場」。
買賣的是現股（整張或零股），不是當沖。不進當沖候選、不影響模擬帳戶；盤中到價提醒見檔尾。
門檻是看指標定義直接定的，沒有用回測挑；要改請由使用者拍板並附日期。

好股　　沿用波段推薦的基本面條件（swing.candidates）：賺錢、單月營收年增 ≥ 0、營收成長 ≥ 5%、EPS 沒有退步、明年本益比 5～20 倍；
　　　　另排除處置、注意、全額交割。缺資料的不猜，另外列出來。
跌過頭　近 20 日低點比之前 60 日高點低至少 20%，而且近 15 日 RSI 曾 ≤ 35。條件看「曾經」，股票轉強後不會從名單掉出去。
階段　　探底中（近 2 日還在破底）→ 止跌觀察 → 剛轉強（站上 5 日線、5 日線上彎、MACD 柱回升）→ 轉強確認（站上月線、近 3 日有量）。
　　　　跌幅已收復一半以上＝大段已過，移出名單。
參考價位　搭配斐波（2026-12-29 使用者要求），都是照規則算的參考價，不是買賣建議。
　進場　　已反彈 8% 以上：等反彈回檔到 0.5～0.618；還沒反彈：低點到低點上方 3%。
　停損　　波段低點下方 1%，但從進場區上緣算最多賠 10%。
　不追價　高過這裡，停損會超過 10%，或到參考出場的空間不到停損的 1.5 倍。
　出場　　這段跌幅回升 0.382／0.5／0.618。離月線、季線、前高、前低 1% 內的標出來，代表兩種算法都指到同一個價位。
訂單　　官方沒有個股訂單數字，用季報的合約負債（客戶先付的訂金）代替，只顯示不篩選；公司沒單列就標資料不足。
"""
import json
import os
import time
import urllib.request
from datetime import date, datetime, timedelta
from urllib.parse import quote

from . import disposal, store, swing
from .debug import TZ
from .research import RB_COST as COST
from .screen import round_down, round_up
from .strategies.panel import Panel, mean
from .strategies.rules import atr, macd_hist, rsi

DIR = os.path.join("data", "rebound")
ORDERS = os.path.join("data", "contract_liab.json")
DROP, RSI_MAX, RSI_DAYS, LOW_DAYS, HIGH_DAYS = -0.20, 35, 15, 20, 60
STEADY, GONE = 2, 0.5
STOP_GAP, MAX_LOSS, MIN_RR = 0.99, 0.10, 1.5
EXITS, BOUNCED, AGREE = (.382, .5, .618), 0.08, 0.01
TURN_MEMORY = 10                              # 近幾天轉強過的才推播（可能有人買了）
STAGES = ("turn", "confirm", "base")          # 顯示順序：剛轉強最前面
NAMES = {"turn": "剛轉強", "confirm": "轉強確認", "base": "止跌觀察", "falling": "探底中", "gone": "已漲過一半"}
HOLD = 20                                     # 紀錄用：最多抱 20 個交易日


# ---------- 技術面 ----------
def tech(b, t):
    """第 t 天是不是跌過頭、在哪個階段。只用 t 當天（含）以前的資料。不符合回 None。"""
    j = min(range(t - LOW_DAYS + 1, t + 1), key=lambda i: (b.l[i], -i))
    lo, hi = b.l[j], max(x for x in b.h[max(0, j - HIGH_DAYS + 1):j + 1] if x)
    if lo / hi - 1 > DROP or min(rsi(b.c[i - 14:i + 1]) for i in range(t - RSI_DAYS + 1, t + 1)) > RSI_MAX:
        return None
    c, m5, m20 = b.c[t], b.ma(t, 5), b.ma(t, 20)
    up5 = m5 >= b.ma(t - 1, 5)
    _, z0, z1 = macd_hist(b.c[t - 59:t + 1])
    todo = [n for ok, n in ((c > m5, "收盤站上 5 日線"), (up5, "5 日線止跌上彎"), (z1 > z0, "MACD 柱回升")) if not ok]
    if (c - lo) / (hi - lo) >= GONE:
        stage = "gone"
    elif t - j < STEADY:
        stage = "falling"
    elif c > m20 and up5 and max(b.v[t - 2:t + 1]) >= mean(b.v[t - 19:t + 1]):
        stage = "confirm"
    else:
        stage = "base" if todo else "turn"
    return {"stage": stage, "low": lo, "high": hi, "lowDays": t - j, "ma5": m5, "ma20": m20, "todo": todo,
            "trigger": max(b.c[t - 4], mean(b.c[t - 3:t + 1]))}      # 明天收在這之上，就會站上 5 日線而且 5 日線上彎


def landmarks(b, t):
    """[(名稱, 價)]：月線、季線，近 60 日前高／前低（左右各 2 根確認，沿用 smc 的找法）。"""
    from .smc import _pivots
    days = [i for i in range(max(0, t - HIGH_DAYS + 1), t + 1) if b.c[i] is not None]
    highs, lows = _pivots([{"h": b.h[i], "l": b.l[i]} for i in days])
    return [("月線", b.ma(t, 20)), ("季線", b.ma(t, 60))] + [("前高", v) for _, v in highs] + [("前低", v) for _, v in lows]


def agree(marks, lo, hi=None):
    """價位（或區間）1% 內有哪些均線、前高、前低。"""
    hi = hi or lo
    return list(dict.fromkeys(n for n, v in marks if lo * (1 - AGREE) <= v <= hi * (1 + AGREE)))


def entry(b, t, x):
    """參考進場區、停損、不追價、出場 1～3（還原價）。每檔都算得出來；空間不到停損 1.5 倍的標 tight。"""
    c, lo, marks = b.c[t], x["low"], landmarks(b, t)
    top = max(b.h[t - x["lowDays"]:t + 1])                     # 反彈以來最高
    fib = top / lo - 1 >= BOUNCED
    z0, z1 = (top - (top - lo) * .618, top - (top - lo) * .5) if fib else (lo, lo * 1.03)
    stop = max(lo * STOP_GAP, z1 * (1 - MAX_LOSS))
    exits = [(r, v) for r in EXITS if (v := lo + (x["high"] - lo) * r) > max(c, z1)]     # 收復不到一半才在名單裡，一定有
    # 不追價：停損不超過 10%，而且到某個出場價的空間有停損的 1.5 倍（從最近的出場價開始找）
    chase = next((p for _, v in exits if (p := min(stop / (1 - MAX_LOSS), (v + MIN_RR * stop) / (1 + MIN_RR))) >= z1 * 0.9999), None)
    tight, chase = chase is None, chase or z1                  # 0.9999：停損剛好 10% 時兩者相等，留浮點誤差
    return {"tight": tight, "buyLow": z0, "buyHigh": z1, "buyWhy": "反彈回檔 0.5～0.618" if fib else "低點附近", "buyAgree": agree(marks, z0, z1),
            "stop": stop, "chase": chase, "exits": [{"fib": r, "px": v, "agree": agree(marks, v)} for r, v in exits]}


def advice(stage, c, e):
    """狀態與一句話（照規則描述，不寫成建議）。價位都已換成原始價。"""
    zone = f"{e['buyLow']:g}～{e['buyHigh']:g}"
    if e["tight"]:
        return "wait", f"離上方壓力太近，拉回 {zone} 空間也不夠，先觀察"
    if stage == "base":
        go = f"還沒轉強，要先收盤站上 {e['trigger']:g}"
        return "watch", go + (f"，{e['chase']:g} 以上不追" if e["trigger"] <= e["chase"] else f"；站上後等拉回 {zone}")
    if c < e["buyLow"]:                                       # 分類照舊（紀錄與排序不變），只是話要講對（2027-01-02）
        return "zone", f"已跌到參考進場區 {zone} 下面，再跌到 {e['stop']:g} 就是停損"
    if c <= e["buyHigh"]:
        return "zone", f"已在參考進場區 {zone}"
    if c <= e["chase"]:
        return "near", f"還沒拉回到 {zone}，但沒超過不追價 {e['chase']:g}"
    return "pullback", f"現價超過不追價 {e['chase']:g}，等拉回 {zone}"


# ---------- 訂單替代：合約負債 ----------
def latest_quarter(day):
    """day 這天應該已經公布的最新一季（季底日期）：Q1 5/15、Q2 8/14、Q3 11/14、年報 3/31。"""
    y, md = day[:4], day[5:]
    if md > "11-14":
        return f"{y}-09-30"
    if md > "08-14":
        return f"{y}-06-30"
    if md > "05-15":
        return f"{y}-03-31"
    return f"{int(y) - 1}-12-31" if md > "03-31" else f"{int(y) - 1}-09-30"


def parse_orders(rows):
    """FinMind 資產負債表列 → {季底: 合約負債（億元）}；流動與非流動相加。"""
    out = {}
    for r in rows or []:
        if "合約負債" in str(r.get("origin_name")) and not str(r.get("type")).endswith("_per") and isinstance(r.get("value"), (int, float)):
            out[r["date"]] = out.get(r["date"], 0) + r["value"] / 1e8
    return {d: round(v, 2) for d, v in out.items()}


def _get(url):
    """不用 sources.http_get：那邊失敗會記成警告、多發一則「更新有問題」通知，這裡缺了只是標資料不足。"""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_orders(st, cfg, codes, today, limit=40, seconds=90, gap=1.0):
    """補抓名單內股票的合約負債（一檔一次請求，每季只需要一次）。沒設網址就不抓；連續失敗 2 次就停，下次再補。"""
    doc = store.load_json(ORDERS, {}) or {}
    urls = (cfg.get("endpoints") or {}).get("finmind_balance") or []
    want, week = latest_quarter(today), (date.fromisoformat(today) - timedelta(days=7)).isoformat()
    todo = [c for c in codes if max(doc.get(c, {}).get("q") or {"": 0}) < want and doc.get(c, {}).get("seen", "") <= week]
    if not urls or not todo:
        return doc
    t0, bad, n = time.time(), 0, 0
    since = f"{int(want[:4]) - 1}-{want[5:7]}-01"
    for c in todo[:limit]:
        if bad >= 2 or time.time() - t0 > seconds:
            break
        try:
            time.sleep(gap)
            r = _get(urls[0].format(code=quote(c), start=since))
            if r.get("status") != 200 or not r.get("data"):   # 沒有資料列＝這次沒問到，不能當成「公司沒單列」
                raise ValueError(str(r.get("msg"))[:80])
        except Exception as ex:  # noqa: BLE001
            bad += 1
            st.info(f"合約負債 {c}", f"沒抓到：{ex!r}"[:160])
            continue
        bad, n = 0, n + 1
        doc[c] = {"seen": today, "q": parse_orders(r["data"])}
    if n:
        _save(ORDERS, doc)
    st.info("合約負債", f"補抓 {n} 檔，還缺 {len(todo) - n} 檔")
    return doc


def orders_view(rec):
    """{"q": 季, "v": 億, "yoy": 年增%}；沒有數字回 None（畫面標資料不足）。"""
    q = (rec or {}).get("q") or {}
    if not q:
        return None
    d = max(q)
    base = q.get(f"{int(d[:4]) - 1}{d[4:]}")
    return {"q": f"{d[:4]}Q{int(d[5:7]) // 3}", "v": q[d], "yoy": round((q[d] / base - 1) * 100) if base else None}


# ---------- 名單 ----------
def _save(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(path + ".tmp", path)


def missing(e):
    """基本面缺哪些欄位；已知條件本來就不合格的回 None（不算缺資料）。"""
    e = e or {}
    if (e.get("eps") is not None and e["eps"] <= 0) or (e.get("revYoY") is not None and e["revYoY"] < 0):
        return None
    return [n for k, n in (("eps", "EPS"), ("revYoY", "單月營收"), ("revCumYoY", "累計營收"), ("pe", "本益比")) if e.get(k) is None]


def scan(p, ext, excl, risky=(), orders=None):
    """最後一天的名單。回傳 {"rows", "falling", "gone", "nodata", "n"}。"""
    T = p.T - 1
    good = {r["code"]: r for r in swing.candidates(p.snaps, ext, p.sectors, excl)}
    bad = {c for v in excl.values() if isinstance(v, (list, dict)) for c in v} | set(risky)
    out = {"rows": [], "falling": [], "gone": [], "nodata": [], "deep": 0}
    for code in p.pool(T):
        b = p.bars[code]
        x = tech(b, T) if code not in bad else None
        if not x:
            continue
        out["deep"] += 1
        c, k, g = b.c[T], b.k[T], good.get(code)
        drop, gain = round((x["low"] / x["high"] - 1) * 100), round((c / x["low"] - 1) * 100, 1)
        brief = {"code": code, "name": b.name, "close": round(c / k, 2), "drop": drop, "gain": gain}
        if g is None:
            miss = missing(ext.get(code))
            if miss and x["stage"] in STAGES:
                out["nodata"].append({**brief, "miss": miss})
            continue
        if x["stage"] not in STAGES:
            out[x["stage"]].append(brief)
            continue
        e = entry(b, T, x)
        px = lambda v, up=False: (round_up if up else round_down)(v / k)
        e = {**e, "buyLow": px(e["buyLow"]), "buyHigh": px(e["buyHigh"]), "chase": px(e["chase"]), "stop": px(e["stop"], True), "trigger": px(x["trigger"], True),
             "exits": [{**z, "px": px(z["px"])} for z in e["exits"]]}
        e["loss"] = round((e["stop"] / e["buyHigh"] - 1) * 100, 1)
        for z in e["exits"]:
            z["up"] = round((z["px"] / e["buyHigh"] - 1) * 100, 1)
        state, how = advice(x["stage"], brief["close"], e)
        turned = x["stage"] != "base" or any((y := tech(b, i)) and y["stage"] in ("turn", "confirm") for i in range(max(80, T - TURN_MEMORY), T))
        prev = tech(b, T - 1) if b.run[T] > 80 else None
        i5, v5 = b.inst(T, 5), sum(b.v[T - 4:T + 1])
        out["rows"].append({**brief, "mkt": b.market, "sec": p.sectors.get(code, ""), "stage": x["stage"], "turned": turned, "state": state, "how": how, "plan": e,
                            "back": round((c - x["low"]) / (x["high"] - x["low"]) * 100), "lowDays": x["lowDays"], "low": round(x["low"] / k, 2),
                            "new": prev is None or prev["stage"] != x["stage"], "rsi": round(rsi(b.c[T - 14:T + 1])),
                            "atr": round((atr(b, T) or 0) / c * 100, 1),
                            "yoy": g["yoy"], "cyoy": g["cyoy"], "eps9": g["eps9"], "mom": g["mom"], "pe": g["pe"], "fpe": g["fpe"], "score": g["score"],
                            "inst5": None if i5 is None else round(i5 / v5 * 100, 1), "mgWarn": g["mgWarn"], "orders": orders_view((orders or {}).get(code))})
    rank = {"zone": 0, "near": 1, "pullback": 2, "watch": 2, "wait": 3}
    out["rows"].sort(key=lambda r: (STAGES.index(r["stage"]), rank[r["state"]], r["plan"]["trigger"] > r["plan"]["chase"], -r["score"], r["code"]))
    return out


# ---------- 前向紀錄 ----------
def settle(b, i, e):
    """名單第 i 天的計畫，隔天在不追價以下進場、最多抱 HOLD 天。回傳扣成本報酬 %；"miss"＝沒買到；None＝還沒結束。
    同一天碰到停損和目標先算停損。"""
    n = i + 1
    if n >= len(b.c):
        return None
    k = b.k[i]
    top, stop, goal = e["chase"] * k, e["stop"] * k, e["exits"][0]["px"] * k
    if b.c[n] is None or b.l[n] > top or b.o[n] <= stop:
        return "miss"
    px = min(b.o[n], top)
    for d in range(n, min(len(b.c), n + HOLD)):
        if b.c[d] is None:
            continue
        out = min(stop, b.o[d]) if b.l[d] <= stop else (max(goal, b.o[d]) if d > n else goal) if b.h[d] >= goal else b.c[d] if d == n + HOLD - 1 else None
        if out is not None:
            return round((out / px - 1) * 100 - COST, 2)
    return None


def track(p):
    """上線後的實際結果：每檔第一次轉強而且沒超過不追價那天起算，結束前同一檔不重複算。"""
    rets, open_n, miss, busy = [], 0, 0, {}
    days = sorted(f[:-5] for f in os.listdir(DIR) if f.endswith(".json")) if os.path.isdir(DIR) else []
    for d in days:
        doc = store.load_json(os.path.join(DIR, d + ".json")) or {}
        if d not in p.dates or doc.get("late"):
            continue
        i = p.dates.index(d)
        for r in doc.get("rows") or []:
            b = p.bars.get(r["code"])
            if r["state"] not in ("zone", "near") or b is None or b.c[i] is None or i <= busy.get(r["code"], -1):
                continue
            x = settle(b, i, r["plan"])
            if x == "miss":
                miss += 1
                continue
            busy[r["code"]] = i + HOLD
            if x is None:
                open_n += 1
            else:
                rets.append(x)
    return {"days": len(days), "n": len(rets), "open": open_n, "miss": miss, "avg": round(mean(rets), 2) if rets else None,
            "win": round(sum(x > 0 for x in rets) / len(rets) * 100) if rets else None}


def daily(st, snaps, cfg, ext, sectors, excl, disp=None, now=None):
    """每次更新網站時跑：算名單、補合約負債、存當天紀錄。回傳給網頁的 dict。下一個交易日開盤後才重跑的不列入紀錄。"""
    now = now or datetime.now(TZ)
    p = Panel(snaps, sectors, refs=store.load_json(os.path.join("data", "strategies", "ref_prices.json"), {}))
    risky = {r["code"] for k in ("active", "upcoming") for r in (disp or {}).get(k) or []}
    res = scan(p, ext, excl, risky, store.load_json(ORDERS, {}))
    if res["rows"]:
        got = fetch_orders(st, cfg, [r["code"] for r in res["rows"]], now.strftime("%Y-%m-%d"))
        for r in res["rows"]:
            r["orders"] = orders_view(got.get(r["code"]))
    day, path = p.dates[-1], os.path.join(DIR, p.dates[-1] + ".json")
    late = now.strftime("%Y-%m-%d %H:%M") >= disposal.next_trading_days(day, 1, cfg.get("skip_dates", ()))[0] + " 09:00"
    if not (late and os.path.exists(path)):
        keep = ("code", "name", "stage", "state", "close", "plan")
        _save(path, {"date": day, "at": now.isoformat(timespec="seconds"), "late": late, "rows": [{k: r[k] for k in keep} for r in res["rows"]]})
    st.info("跌深好股", {NAMES[s]: sum(r["stage"] == s for r in res["rows"]) for s in STAGES})
    return {"date": day, "provisional": bool((snaps[-1].get("meta") or {}).get("provisional")), "names": NAMES, "track": track(p), **res}


# ---------- 盤中到價提醒（2026-12-29 使用者要求：「到支撐或跌破壓力位推播通知」） ----------
# 用監控名單與全清單掃描（約每分鐘一輪）的報價；不在收錄清單的（近 5 日量縮），live.py 會接在掃描清單後面一起抓（2026-12-30）。每檔每個價位一天一次，開關在通知篩選。
PUSH = {"rb_support": ("🟢", "到支撐"), "rb_break": ("🔻", "跌破支撐"), "rb_resist": ("🚀", "突破壓力")}


def watch_list(doc, today, skip=()):
    """market.json 的名單 → 今天要盯的股票：已轉強，或近 10 天轉強過的（還沒轉強過的沒有人會照規則買，不吵）。
    名單不是上一個交易日收盤算的就不用。"""
    if not doc or not doc.get("date") or disposal.next_trading_days(doc["date"], 1, skip)[0] != today:
        return {}
    return {r["code"]: r for r in doc.get("rows") or [] if r.get("turned")}


def _refs(r, lv):
    """每則提醒都附的參考價。"""
    ex = "／".join(f"{v:g}（{z['fib']}{'・近' + '、'.join(z['agree']) if z['agree'] else ''}）" for z, v in zip(r["plan"]["exits"], lv["exits"]))
    return f"　參考進場 {lv['buyLow']:g}～{lv['buyHigh']:g}（{r['plan']['buyWhy']}），停損 {lv['stop']:g}，不追價 {lv['chase']:g}\n　參考出場 {ex}"


def hits(r, q, sent):
    """這筆報價碰到哪些價位 → [(事件, 文字)]。昨收在價位另一邊、現在到了才算（跳空越過也算）。sent 記已通知的，重啟不重發。"""
    z, y, e = q.get("z"), q.get("y"), r["plan"]
    if not z or not y or q.get("est"):
        return []
    f = y / r["close"]                                        # 除權息當天參考價會變，價位跟著調
    adj = lambda v: v if abs(f - 1) < 0.002 else round_down(v * f)
    lv = {**{k: adj(e[k]) for k in ("stop", "buyLow", "buyHigh", "chase", "trigger")}, "exits": [adj(z_["px"]) for z_ in e["exits"]]}
    sup = next((v for v in (lv["buyHigh"], lv["buyLow"]) if y > v), None)
    out = []

    def add(kind, level, tail):
        if ("rb", r["code"], kind, level) not in sent:
            sent.add(("rb", r["code"], kind, level))
            out.append((kind, f"{r['code']} {r['name']} 現價 {z:g}，{tail}\n{_refs(r, lv)}"))
    if y > lv["stop"] and z <= lv["stop"]:
        if sup:                                               # 一路跌穿：只講跌破，不再補一則「到支撐」
            sent.add(("rb", r["code"], "rb_support", "zone"))
        add("rb_break", "stop", f"跌破參考停損 {lv['stop']:g}")
    elif sup and z <= sup:
        add("rb_support", "zone", f"到支撐 {sup:g}" + (f"，還沒轉強（要收盤站上 {lv['trigger']:g}）" if r["stage"] == "base" else ""))
    up = [(n, v) for n, v in enumerate(lv["exits"], 1) if y < v <= z]
    if up:
        n, v = up[-1]
        for m, _ in up[:-1]:                                  # 一次越過好幾個：只講最高的
            sent.add(("rb", r["code"], "rb_resist", m))
        add("rb_resist", n, f"突破壓力 {v:g}（參考出場 {n}）")
    return out


def push_texts(items):
    """同一輪的提醒依事件合併，一種事件一則。回傳 [(事件, 文字)]。"""
    return [(k, f"{icon}【跌深好股】{word}\n" + "\n".join(t for kk, t in items if kk == k))
            for k, (icon, word) in PUSH.items() if any(kk == k for kk, _ in items)]
