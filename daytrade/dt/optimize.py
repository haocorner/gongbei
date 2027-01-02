"""優化調整原本的（2027-01-02 使用者拍板，只配對記錄不套用）。

1. 訊號暴增口徑：2026-12-30 盤後合併背景錯開掃描（每批每分鐘一次），
   12/31 起全清單覆蓋；此前一輪 45 秒預算常掃不完後段。盤中訊號量
   12/31 起為新口徑，與此前不可直接比（分段標示，見 scanSegment）。
   去重查核：盤中選股每檔每日一次（picked 旗標），12/31 pick 100 筆
   100 個不同代號，無重複計數。
2. 隔日沖配對：A 現行 50% 分倉／B 降倉 25%／C 封單品質濾網
   （sealQ ≥ 買得到樣本中位，暫定門檻，50% 分倉）。同事件、同排序
   （成交值）、同每筆名目與封頂，只差分倉額度／濾網。
3. 盤中選空嚴濾網配對：A 現行（量比≥3、主動賣≥65%、跌1~3%）／
   B 嚴版（量比≥4、主動賣≥75%、跌1.5~3%，暫定參數）。推播維持關閉。
4. 影子去重：跌深好股名單 vs 九策略訊號同日同股重疊統計；
   超跌反轉已於 12/29 併入跌深好股、跌深反彈 A/B/C 已於 12/31
   停掉（n=0），不刪影子不改計分，只顯示去重後 n 與重疊率。

不改選股／門檻／停損／通知／現行分倉。升級門檻配對 n≥30 週檢討判讀。
"""
import statistics

PAIR_MIN_N = 30
SCAN_SEGMENT_DATE = "2026-12-31"   # 背景錯開掃描全覆蓋首日（12/30 盤後合併）
ON_CAP_A = 500_000                 # A/C 分倉額度（權益 100 萬 × 50%）
ON_CAP_B = 250_000                 # B 降倉版（25%）
PICK_SHORT_STRICT = {"ratio": 4.0, "share": 75, "pctMin": 1.5, "pctMax": 3.0}  # 暫定
FLOOR_PCT = -3.2


def _stats(nets, pcts=None, capital=1_000_000):
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x < 0]
    peak, max_dd, eq = capital, 0.0, capital
    for x in nets:
        eq += x
        peak = max(peak, eq)
        max_dd = min(max_dd, (eq - peak) / peak * 100)
    return {"n": len(nets), "net": round(sum(nets)),
            "winRate": round(len(wins) / len(nets) * 100) if nets else None,
            "pf": round(sum(wins) / -sum(losses), 2) if losses else None,
            "avgPct": round(sum(pcts) / len(pcts), 2) if pcts else None,
            "maxDD": round(max_dd, 2)}


def _on_sim(events, cap, seal_min=None):
    """隔日沖同事件模擬：每日依成交值排序、每筆名目多10萬/空5萬（漲跌停 fill 減半），
    分倉額度 cap 內依序進帳；seal_min 有值時 sealQ 低於門檻或缺值不進。"""
    nets, pcts, skipped = [], [], 0
    by_date = {}
    for e in events:
        by_date.setdefault(e["date"], []).append(e)
    for date in sorted(by_date):
        used = 0
        for e in sorted(by_date[date], key=lambda x: -(x.get("val") or 0)):
            if seal_min is not None and (e.get("sealQ") is None or e["sealQ"] < seal_min):
                skipped += 1
                continue
            orig = 50_000 if e.get("side") == "short" else 100_000
            if used + orig > cap:
                skipped += 1
                continue
            used += orig
            pct = max(e["ret"], FLOOR_PCT)
            nets.append(round(orig * e.get("fill", 1.0) * pct / 100))
            pcts.append(pct)
    out = _stats(nets, pcts)
    out["skipped"] = skipped
    return out


def overnight_pair(events):
    """events＝買得到的隔日沖逐筆 {date,code,side,ret(已扣成本%),val,sealQ,fill}。"""
    seals = [e["sealQ"] for e in events if e.get("sealQ") is not None]
    seal_min = round(statistics.median(seals), 1) if seals else None
    return {"a": _on_sim(events, ON_CAP_A), "b": _on_sim(events, ON_CAP_B),
            "c": _on_sim(events, ON_CAP_A, seal_min) if seal_min is not None else _stats([]),
            "sealMin": seal_min, "sealN": len(seals), "events": len(events),
            "pairMinN": PAIR_MIN_N,
            "note": "A 現行50%分倉／B 降倉25%／C sealQ≥中位（暫定）＋50%分倉；同事件同排序，只記錄不套用"}


def pick_short_strict(e):
    """嚴版濾網（暫定）：量比≥4、主動賣比≥75%、跌幅1.5~3%。缺欄位不通過。"""
    s = PICK_SHORT_STRICT
    return bool(e.get("ratio") is not None and e["ratio"] >= s["ratio"]
                and e.get("share") is not None and e["share"] >= s["share"]
                and e.get("pct") is not None and -s["pctMax"] <= e["pct"] <= -s["pctMin"])


def pick_short_pair(events):
    """events＝盤中選空逐筆 {date,code,ratio,share,pct,ret}；ret 再扣滑價0.1%、封頂-3.2%，每筆5萬。"""
    def sim(rows):
        pcts = [max(round(e["ret"] - 0.1, 2), FLOOR_PCT) for e in rows]
        return _stats([round(50_000 * p / 100) for p in pcts], pcts)
    strict = [e for e in events if pick_short_strict(e)]
    return {"a": sim(events), "b": sim(strict), "strict": PICK_SHORT_STRICT,
            "pairMinN": PAIR_MIN_N,
            "note": "A 現行／B 嚴版（量比≥4、主動賣≥75%、跌1.5~3%，暫定）；選空推播維持關閉，只記錄"}


def scan_segment(flow_by_date):
    """盤中訊號量分段：12/31 前（掃描覆蓋不全）vs 12/31 起（背景錯開全覆蓋）。
    flow_by_date＝{date:[events]}，只計 pick/flow/streak；附 pick 去重查核。"""
    def agg(dates):
        kinds, pick_keys, pick_n = {}, set(), 0
        for d in dates:
            for e in flow_by_date.get(d, []):
                if e.get("type") not in ("pick", "flow", "streak"):
                    continue
                kinds[e["type"]] = kinds.get(e["type"], 0) + 1
                if e["type"] == "pick":
                    pick_n += 1
                    pick_keys.add((d, e.get("code"), e.get("side")))
        return {"days": len(dates), "kinds": kinds, "total": sum(kinds.values()),
                "perDay": round(sum(kinds.values()) / len(dates), 1) if dates else None,
                "pickN": pick_n, "pickDup": pick_n - len(pick_keys)}
    dates = sorted(flow_by_date)
    return {"segmentDate": SCAN_SEGMENT_DATE,
            "before": agg([d for d in dates if d < SCAN_SEGMENT_DATE]),
            "after": agg([d for d in dates if d >= SCAN_SEGMENT_DATE]),
            "note": "12/30盤後合併背景錯開掃描（每批每分鐘），12/31起全清單覆蓋；此前45秒預算常掃不完，訊號量與PF分段看不可直接比。pick每檔每日一次，去重查核dup應為0"}


def shadow_dedup(rebound_by_date, strat_by_date, flow_by_date):
    """超跌相關影子重疊：跌深好股 vs 九策略訊號（同日同股）；盤中三訊號同日同股重疊一併盤點。"""
    # 只算最新跌深名單日之前的日期：當日九策略檔在 paper 之後才寫入，
    # 算進去會讓同輪重跑結果不冪等、且當日重疊本來就讀不到
    _last = max(rebound_by_date) if rebound_by_date else ""
    rb = {(d, r.get("code")) for d, rows in rebound_by_date.items() if d < _last
          for r in rows if r.get("code")}
    st = {(d, s.get("code")) for d, rows in strat_by_date.items() if d < _last
          for s in rows if s.get("code")}
    both = rb & st
    flow_keys = {}
    for d, evs in flow_by_date.items():
        for e in evs:
            if e.get("type") in ("pick", "flow", "streak") and e.get("code"):
                flow_keys.setdefault((d, e["code"]), set()).add(e["type"])
    multi = {k: v for k, v in flow_keys.items() if len(v) > 1}
    return {"reboundN": len(rb), "stratN": len(st), "overlapN": len(both),
            "dedupN": len(rb | st),
            "overlapRate": round(len(both) / len(rb) * 100) if rb else None,
            "flowMultiN": len(multi), "flowKeysN": len(flow_keys),
            "note": "超跌反轉12/29已併入跌深好股、跌深反彈A/B/C 12/31已停（n=0）；重疊率＝兩邊同日同股÷跌深好股。未結算報酬不計PF，不刪影子不改計分"}


def build(on_events, pick_short_events, flow_by_date, rebound_by_date, strat_by_date):
    return {"overnight": overnight_pair(on_events),
            "pickShort": pick_short_pair(pick_short_events),
            "scanSegment": scan_segment(flow_by_date),
            "dedup": shadow_dedup(rebound_by_date, strat_by_date, flow_by_date),
            "pairMinN": PAIR_MIN_N}
