"""題材資金排行（2026-12-28 新增，影子版）。

30 個熱門題材成分股對照（人工維護、成分會重疊），用既有快照算
題材成交值占全市場比重：今天 vs 前 20 日平均，占比上升＝資金流入。
只顯示觀察、不計分、不改選股／通知規則；累積後再檢討是否進輪替判斷。
占比分母是全市場普通股成交值，題材重疊時各題材占比不可相加。
"""

THEMES = {
    "液冷散熱": "3017 3324 2421 3653 6230 3338 8996 3483".split(),
    "AI伺服器": "2317 2382 3231 6669 2356 2376 2377 3706 4938".split(),
    "CoWoS先進封裝": "2330 3711 6239 2449 6147 3374 6187 3583 1560".split(),
    "HBM記憶體": "2408 2344 8299 3260 2451 4967 8271 3006".split(),
    "ABF載板": "3037 8046 3189".split(),
    "PCB": "4958 2383 2368 6274 6213 2367 2313 3044 6191".split(),
    "光通訊CPO": "3450 3081 3363 4979 6442 3163 4908 2345".split(),
    "ASIC與IP": "3661 3443 3035 3529 6533 6643 2454".split(),
    "機器人": "2359 2464 2049 1536 8374 1597 4576 6188".split(),
    "低軌衛星": "3491 6285 2314 5222 2485 3138 2419".split(),
    "網通": "2345 5388 3596 6285 4906 2444 3062".split(),
    "重電電力": "1513 1519 1503 1514 1612 1609 1605 1504".split(),
    "綠能": "3576 6244 6443 3708 9958 6806 6869".split(),
    "電動車充電": "2308 1536 2231 5243 2457 4571 6412".split(),
    "車用電子": "6279 3665 2497 3227 2360 5243".split(),
    "半導體設備": "3680 3583 6187 3131 6640 1560 3413 5443 2467".split(),
    "檢測量測": "2360 6223 6510 2449 3587 3289".split(),
    "資安": "7765 6690 6590 3029 6214 3564 2471".split(),
    "軟體AI應用": "2468 6614 7547 6751 6214 3029 2427 6112".split(),
    "生技新藥": "6446 4743 6547 4142 1795 4105 1789".split(),
    "醫療器材": "4107 4736 4121 4164 4123".split(),
    "航運": "2603 2609 2615 2618 2610 2637 5609".split(),
    "金融": "2881 2882 2886 2891 2885 5880 2884".split(),
    "營建資產": "2542 5522 2501 2548 3056 1802 1101".split(),
    "觀光餐飲": "2727 2707 2731 5706 2723 1268 2729".split(),
    "遊戲": "3293 3546 6111 3083 4946 6180".split(),
    "電子通路": "3702 3036 2347 8112 3090 3048".split(),
    "被動元件": "2327 2492 3026 6173 6449 2375".split(),
    "矽晶圓": "6488 5483 3532 6182 3016".split(),
    "智慧工廠": "2049 1590 2359 2464 6188 2308 8374".split(),
}


def _stock(c):
    return len(c) == 4 and c.isdigit() and not c.startswith("00")


def theme_flow(snaps, themes=None, look=20):
    """題材成交值占比排行：回傳 {date, look, total, rows}，rows 依占比增幅 d 排序。

    每列：題材、檔數、今日成交值（億）、占比%、前 look 日平均占比、增幅（點）、
    占比倍數、成交值加權漲幅（今日/5日）、漲跌家數、漲停檔數、連續流入天數
    （占比連續高於前一日）、占比走勢、成交值前 3 名成分股。
    """
    themes = themes or THEMES
    win = snaps[-(look + 1):]
    if len(win) < 6:
        return None
    tot = []
    for sn in win:
        tot.append(sum(q["value"] for c, q in sn["quotes"].items()
                       if _stock(c) and q.get("value")) or 1.0)
    last = win[-1]["quotes"]
    ago = lambda k: win[max(0, len(win) - 1 - k)]["quotes"]  # noqa: E731
    out = []
    for name, codes in themes.items():
        members = [c for c in codes if c in last and last[c].get("close") and last[c].get("value")]
        if len(members) < 3:
            continue
        shares = []
        for sn, t in zip(win, tot):
            v = sum((sn["quotes"].get(c) or {}).get("value") or 0.0 for c in codes)
            shares.append(round(v / t * 100, 2))
        prev = shares[:-1]
        base = sum(prev) / len(prev) if prev else 0.0
        val = sum(last[c]["value"] for c in members)
        streak = 0
        for i in range(len(shares) - 1, 0, -1):
            if shares[i] > shares[i - 1]:
                streak += 1
            else:
                break

        def wchg(k):
            num = den = 0.0
            for c in members:
                p0 = (ago(k).get(c) or {}).get("close") if k > 1 else last[c].get("prev_close")
                if p0:
                    num += last[c]["value"] * (last[c]["close"] / p0 - 1) * 100
                    den += last[c]["value"]
            return round(num / den, 2) if den else None

        chg1 = [(last[c]["close"] / last[c]["prev_close"] - 1) * 100
                for c in members if last[c].get("prev_close")]
        top = sorted(members, key=lambda c: -last[c]["value"])[:3]
        out.append({"s": name, "n": len(members), "val": round(val / 1e8, 1),
                    "share": shares[-1], "base": round(base, 2),
                    "d": round(shares[-1] - base, 2),
                    "r": round(shares[-1] / base, 2) if base else None,
                    "chg1": wchg(1), "chg5": wchg(5),
                    "up": sum(x > 0 for x in chg1), "dn": sum(x < 0 for x in chg1),
                    "lu": sum(x >= 9.4 for x in chg1), "streak": streak, "hist": shares,
                    "top": [[c, last[c].get("name", c),
                             round((last[c]["close"] / last[c]["prev_close"] - 1) * 100, 2)
                             if last[c].get("prev_close") else None,
                             round(last[c]["value"] / 1e8, 1)] for c in top]})
    out.sort(key=lambda x: -x["d"])
    return {"date": win[-1]["date"], "look": len(win) - 1,
            "total": round(tot[-1] / 1e8), "rows": out}
