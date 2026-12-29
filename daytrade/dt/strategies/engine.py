"""九策略影子：每次網站更新時順便跑（web.build_web 呼叫），只寫自己的檔案，不碰候選、績效與推播。

data/strategies/signals/YYYY-MM-DD.json  資料日當天的訊號與生命週期轉換；下一個交易日 09:00 後不再改寫
data/strategies/lifecycle.json           最新一天的狀態；lifecycle_prev.json 是前一個交易日的，同一天重跑從它重推
data/strategies/trades.json              已結束的影子交易，只增不刪
data/strategies/accounts.json           各策略模擬倉（accounts.py）；accounts_prev.json 是前一個交易日的
data/strategies/ref_prices.json          盤後暫定快照帶到的除權息參考價
docs/data/strategies.json                strategies.html 用
"""
import json
import os
from datetime import datetime

from .. import store
from ..debug import TZ
from ..disposal import next_trading_days
from . import accounts, backtest, base, fundamentals, lifecycle
from .panel import MIN_RUN, Panel, is_stock
from .rules import DESC, GROWTH_ONE, MERGED, NAMES, PICKERS
from .score import GRADES, WEIGHTS

DIR = os.path.join("data", "strategies")
SIG_DIR = os.path.join(DIR, "signals")
LIFE, LIFE_PREV = os.path.join(DIR, "lifecycle.json"), os.path.join(DIR, "lifecycle_prev.json")
ACC, ACC_PREV = os.path.join(DIR, "accounts.json"), os.path.join(DIR, "accounts_prev.json")
TRADES, REFS = os.path.join(DIR, "trades.json"), os.path.join(DIR, "ref_prices.json")


def _save(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)       # 寫到一半中斷不會留下壞檔


def _read(path, default):
    """讀自己的紀錄檔；檔案在但讀不出來就停手，不要用空的蓋掉。"""
    if not os.path.exists(path):
        return default
    doc = store.load_json(path)
    if doc is None:
        raise ValueError(f"{path} 讀不出來，這次不更新，避免蓋掉紀錄")
    return doc


def record_refs(snaps):
    """暫定快照（MIS）的昨收就是除權息參考價；官方快照會把它蓋成假值，所以先記下來。"""
    refs = _read(REFS, {})
    if len(snaps) >= 2 and (snaps[-1].get("meta") or {}).get("provisional"):
        prev, day = snaps[-2]["quotes"], {}
        for c, q in snaps[-1]["quotes"].items():
            pc, y = (prev.get(c) or {}).get("close"), q.get("prev_close")
            if is_stock(c) and pc and y and abs(y / pc - 1) > 1e-4:
                day[c] = y
        if day and refs.get(snaps[-1]["date"]) != day:
            refs[snaps[-1]["date"]] = day
            _save(REFS, refs)
    return refs


def update_lifecycle(p, hits):
    """推進生命週期到最後一天。回傳 (狀態（還原價）, 最後一天的轉換)。"""
    T = p.T - 1
    today = p.dates[T]
    cur, prev = _read(LIFE, None), _read(LIFE_PREV, None)
    if cur and cur["date"] > today:
        raise ValueError(f"生命週期已推到 {cur['date']}，比資料日 {today} 新")
    if cur and cur["date"] == today:
        src = prev                 # 同一天重跑：從前一個交易日重推
    else:
        src = cur
    if src and src["date"] in p.dates:
        i = p.dates.index(src["date"])
        states = lifecycle.rescale(src["stocks"], p, i, to_raw=False)
    else:                          # 第一次，或中斷太久接不上：從視窗起點重建
        i, states = MIN_RUN - 2, {}
    events = []
    for t in range(i + 1, T + 1):
        if t == T:                 # 先留下前一天的狀態，同一天重跑才接得回來
            before = {"date": p.dates[T - 1], "stocks": lifecycle.rescale(states, p, T - 1, to_raw=True)}
            if prev != before:
                _save(LIFE_PREV, before)
            states = lifecycle.rescale(before["stocks"], p, T - 1, to_raw=False)   # 從存檔值接下去，重跑才會完全一樣
        events = lifecycle.step(p, states, t, hits if t == T else None)
    _save(LIFE, {"date": today, "stocks": lifecycle.rescale(states, p, T, to_raw=True)})
    return states, events


def track(p):
    """影子交易：讀存檔的訊號，用跟回測同一套進出場結算。回傳 (已結束, 進行中)。"""
    done, live, ctrl = _read(TRADES, {}), [], {}
    busy = {}
    for k, r in done.items():
        _, s, c = k.split("|")
        busy[s, c] = max(busy.get((s, c), ""), r["busy"])
    n0 = len(done)
    for f in sorted(os.listdir(SIG_DIR)) if os.path.isdir(SIG_DIR) else []:
        d = f[:-5]
        if not f.endswith(".json") or d not in p.dates:
            continue
        t, doc = p.dates.index(d), store.load_json(os.path.join(SIG_DIR, f)) or {}
        if doc.get("late") or t == p.T - 1:      # 開盤後才補算的不算數；今天的訊號還沒進場
            continue
        for s in doc.get("signals") or []:
            key, who = f"{d}|{s['strategy']}|{s['code']}", (s["strategy"], s["code"])
            b = p.bars.get(s["code"])
            if key in done or b is None or busy.get(who, "") >= d:
                continue
            r = backtest.one(b, t, {x: s[x] * b.k[t] for x in ("entryMax", "stop", "target")})
            if "miss" in r:
                done[key] = {"miss": r["miss"], "busy": d}
                continue
            c = ctrl.setdefault(t, None) or backtest.control(p, t)
            ctrl[t] = c
            m = f"h{backtest.MAIN}"
            row = {"name": s["name"], "kind": s["kind"], "regime": s.get("regime"), "score": s.get("score"), "grade": s.get("grade"), "in": p.dates[r["e"]], "px": round(b.o[r["e"]] / b.k[r["e"]], 2),
                   "status": r["status"], "why": r["why"], "plan": round(r["plan"], 2), "out": p.dates[r["x"]] if r["status"] == "closed" else None,
                   "h10": None if r[m] is None else round(r[m], 2), "x10": None if r[m] is None or c[m] is None else round(r[m] - c[m], 2)}
            if r["status"] == "closed" and r[m] is not None:
                done[key] = {**row, "busy": p.dates[max(r["x"], min(p.T - 1, t + backtest.MAIN))]}
                busy[who] = done[key]["busy"]
            else:
                live.append({"key": key, **row})
                busy[who] = "9999"
    if len(done) != n0 and p.snaps[-1].get("inst"):   # 盤後暫定資料（股票較少、沒有法人）只算給畫面看，等官方資料到齊才定案
        _save(TRADES, done)
    return done, live


def update_accounts(p, cfg):
    """推進模擬倉。單獨包起來：這裡出錯不影響訊號與生命週期。"""
    def sig_of(d):
        doc = store.load_json(os.path.join(SIG_DIR, d + ".json")) or {}
        return [] if doc.get("late") else [s for s in doc.get("signals") or [] if s["kind"] != GROWTH_ONE]
    doc, keep = accounts.advance(p, _read(ACC, None), _read(ACC_PREV, None), sig_of, cfg)
    if keep:
        _save(ACC_PREV, keep)
    _save(ACC, doc)
    return {"start": doc["start"], "stats": {k: {**accounts.summary(a), "hold": [{"code": c, "name": p.bars[c].name if c in p.bars else c, "in": s["in"], "cost": round(s["cost"]),
                                                                                  "pct": round((s["units"] * s["last"] / s["cost"] - 1) * 100, 2)} for c, s in a["pos"].items()]}
                                                  for k, a in doc["accounts"].items()}}


def track_grades(done):
    """上線後各級的影子績效（八個策略合計）。"""
    out = {}
    for g, _ in GRADES:
        xs = [r for r in done.values() if r.get("grade") == g and r.get("x10") is not None]
        ok = len(xs) >= backtest.MIN_N
        out[g] = {"n": len(xs), "ok": ok, "net": round(sum(r["h10"] for r in xs) / len(xs), 2) if ok else None,
                  "excess": round(sum(r["x10"] for r in xs) / len(xs), 2) if ok else None}
    return out


def track_stats(done):
    out = {}
    for s in PICKERS:
        rows = [r for k, r in done.items() if k.split("|")[1] == s and "miss" not in r]
        xs = [r for r in rows if r["x10"] is not None]
        ok = len(xs) >= backtest.MIN_N
        out[s] = {"n": len(rows), "ok": ok, "net": round(sum(r["h10"] for r in xs) / len(xs), 2) if ok else None,
                  "excess": round(sum(r["x10"] for r in xs) / len(xs), 2) if ok else None,
                  "plan": round(sum(r["plan"] for r in rows) / len(rows), 2) if ok else None}
    return out


STREAK = 10


def streaks(p, signals, on):
    """{"策略|代號": 連續第幾個交易日符合（含今天，最多數到 STREAK）}。只給畫面標「今天新出現」，不影響訊號。
    營收獲利成長要用當時看到的營收，回頭重算會用到後來的數字，所以讀每天存的訊號；前一天沒有存檔就不標。"""
    T, live = p.T - 1, {(s["strategy"], s["code"]) for s in signals}
    if T < 1 or not os.path.exists(os.path.join(SIG_DIR, p.dates[T - 1] + ".json")):
        live = {x for x in live if x[0] != "growth"}
    out = {f"{s}|{c}": 1 for s, c in live}
    only = [k for k in PICKERS if k in on and k != "growth"]
    for t in range(T - 1, max(MIN_RUN - 1, T - STREAK), -1):
        if not live:
            break
        doc = store.load_json(os.path.join(SIG_DIR, p.dates[t] + ".json")) or {}
        live &= {(s["strategy"], s["code"]) for s in base.scan(p, t, only=only) + [x for x in doc.get("signals") or [] if x["strategy"] == "growth"]}
        for s, c in live:
            out[f"{s}|{c}"] += 1
    return out


def enabled(cfg):
    """config.json 的 strategies：{策略: true/false}，沒寫的當開啟。關掉只是不再產生新訊號，舊紀錄與進行中的影子交易照留照算。"""
    sw = (cfg or {}).get("strategies") or {}
    return [k for k in NAMES if sw.get(k, True)]


def daily(snaps, cfg=None, out_dir="docs", ext=None, sectors=None, now=None):
    """回傳一句摘要（寫進除錯報告）。出錯由呼叫端接住，只影響這一頁。"""
    now = now or datetime.now(TZ)
    snaps = [s for s in snaps if s and s.get("quotes")]
    if len(snaps) < MIN_RUN + 1:
        return f"快照只有 {len(snaps)} 天，至少要 {MIN_RUN + 1} 天"
    p = Panel(snaps, sectors, dict(store.load_json(os.path.join("data", "taiex_hist.json"), [])), record_refs(snaps))
    T = p.T - 1
    day, path = p.dates[T], os.path.join(SIG_DIR, f"{p.dates[T]}.json")
    closed = now.strftime("%Y-%m-%d %H:%M") >= next_trading_days(day, 1, (cfg or {}).get("skip_dates", ()))[0] + " 09:00"
    old = _read(path, None)
    if old and closed:                         # 下一個交易日已開盤：訊號定案，不再改
        doc = old
    else:
        on = enabled(cfg)
        pe = {c: e.get("pe") for c, e in (ext or {}).items()}
        errors = []
        sig = base.scan(p, T, fundamentals.known(now.strftime("%Y-%m-%d"), pe), only=on, errors=errors)
        hits = {}
        for s in sig:
            e = (ext or {}).get(s["code"]) or {}
            s["aux"] = {k: e[k] for k in ("bigChg", "mgChg") if e.get(k) is not None}   # 大戶、融資只附註，不參與判斷
            hits.setdefault(s["code"], []).append(s["strategy"])
        events = update_lifecycle(p, hits)[1] if "lifecycle" in on else []
        doc = {"date": day, "generatedAt": now.isoformat(timespec="seconds"), "late": closed,
               "provisional": bool((snaps[-1].get("meta") or {}).get("provisional")), "inst": bool(snaps[-1].get("inst")),
               "on": on, "regime": p.regime(T), "pool": len(p.pool(T)), "signals": sig,
               "events": [{**e, "name": p.bars[e["code"]].name} for e in events], "errors": errors}
        _save(path, doc)
    done, live = track(p)
    try:
        acc = update_accounts(p, cfg)
    except Exception as ex:  # noqa: BLE001
        acc = {"error": f"{ex!r}"[:200]}
    play = {k: {x: s[x] for x in ("min", "max", "positions", "stages", "capital", "risk")} for k in accounts.GROUP for s in [accounts.settings(cfg, k)]}
    try:
        streak = streaks(p, doc["signals"], doc["on"])
    except Exception:  # noqa: BLE001  只是標籤，算不出來就不標
        streak = {}
    life = _read(LIFE, {"date": None, "stocks": {}})
    stocks = [{"code": c, "name": p.bars[c].name, "sec": p.sectors.get(c, ""), **{k: s.get(k) for k in ("stage", "since", "days", "why", "start", "dd", "fake", "tags", "hist")},
               "gain": round((p.bars[c].c[T] / p.bars[c].k[T] / s["startPx"] - 1) * 100, 1) if p.bars[c].c[T] else None,
               "peak": round((s["hi"] / s["startPx"] - 1) * 100, 1)}
              for c, s in life["stocks"].items() if c in p.bars]
    _save(os.path.join(out_dir, "data", "strategies.json"),
          {**{k: v for k, v in doc.items() if k != "events"}, "updated": now.strftime("%Y-%m-%d %H:%M"), "names": NAMES, "desc": DESC, "order": list(PICKERS), "weights": WEIGHTS, "streak": streak, "streakMax": STREAK, "merged": MERGED, "growthOne": GROWTH_ONE,
           "accounts": acc, "play": {**play, "groupName": {k: accounts.GROUP_NAME[g] for k, g in accounts.GROUP.items()}, "advCap": accounts.ADV_CAP},
           "plan": {"atr": base.STOP_ATR, "min": base.STOP_MIN, "max": base.STOP_MAX, "r": base.TARGET_R, "hold": base.MAX_HOLD, "gap": base.ENTRY_GAP},
           "lifecycle": {"date": life["date"], "stages": list(lifecycle.STAGES), "stocks": stocks, "events": doc["events"]},
           "track": {"minN": backtest.MIN_N, "stats": track_stats(done), "grades": track_grades(done), "live": live}})
    n = {k: sum(s["strategy"] == k for s in doc["signals"]) for k in PICKERS}
    return f"{day}：" + "、".join(f"{NAMES[k]} {v}" for k, v in n.items()) + (f"；錯誤 {doc['errors']}" if doc["errors"] else "") + (f"；模擬倉略過 {acc['error']}" if acc.get("error") else "")
