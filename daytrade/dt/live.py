"""盤中即時監控：輪詢證交所 MIS 即時行情，碰到條件就推 Discord（webhook）。

監控對象：docs/picks.json 的做多／做空候選 ＋ config.live.watch 自訂代號。
通知類型：
  1. 紀律下單（做多、做空各自方向）：
     - 不對不進：到進場價還要站上均價線、紅K（做空反向）、離進場價 1% 內、不近漲停，才發「進場確認」；不符發「⏸️ 不進」
     - 該停要停：碰停損立即出場；走到目標一半停損上移到成本（保本）
     - 該走要走、放大獲利：到目標先出一半，其餘用移動停利（最高點回落「目標−進場」的一半就出）
  2. 漲跌幅跨過 ±3% / 5% / 7% / 9%（可在 config.live.pct_steps 改）
  3. 大額成交：近 N 秒成交金額 ≥ 門檻（門檻依各檔近 5 日均成交值等比例調整；以成交價對上一刻委買賣價判斷內外盤，只是粗估）
  4. 委買／委賣大單：最佳五檔裡單一價位掛單金額 ≥ 門檻（同一價位同方向 10 分鐘內只通知一次）
  5. 做多候選的盤中策略訊號（09:05 前不發，避開開盤情緒）：
     - ORB 開盤區間突破：突破開盤 5 分鐘高點且量增
     - 均價線回測不破：站上當日均價線（VWAP，用輪詢的累計量估算）→ 回測均價線附近守住 → 再轉強
     - N 字突破：盤中最高漲 2% 以上 → 回檔 1% 以上但守住均價線 → 放量突破前高
     - 開盤量能：開盤 15 分鐘成交值達近 5 日均成交值 20% 以上
     接近漲停（漲停價 2% 內）的訊號會加註「不追」。
  6. 做空候選的盤中訊號（09:15 前不發，先觀察 15 分鐘）：
     - 爆量漲不動：量能是開盤以來平均的 2 倍以上，價格卻沒創高、離高點 0.5% 以上
     - 大單倒貨：近 60 秒大額成交以內盤為主，且價格在均價線下
     - 五檔賣壓：委賣五檔總張數是委買的 2.5 倍以上，且價格在均價線下
     - 反彈均價線不過：跌破均價線 → 反彈到均價線附近 → 再跌 0.8%
     - 午盤空點：12:00 後大盤開高走低，弱勢股反彈 0.8% 後再轉弱
     - 急殺回補：已到做空進場價後，3 分鐘內急跌 1.5% 以上
     大盤開低（加權指數開盤跌 0.5% 以上）或個股漲幅已逾 8% 時，加註「不追空」。
當天的大單／大掛單／策略訊號寫到 docs/data/live_events.json，網站總覽會列出。
來源是 MIS 公開網頁用的非官方介面，延遲約 5 秒；不是逐筆資料，也看不到法人盤中買賣。
"""
import http.client
import io
import json
import os
import queue
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime, timedelta
from http.cookiejar import CookieJar

from . import notify_filter as nf
from .screen import long_observe, short_observe
from . import output
from . import rebound as rebound_list
from .debug import TZ, Run, die, redact

LIVE_DEFAULT = {"poll_sec": 15, "scan_sec": 55, "start": "08:55", "open": "09:00", "end": "13:36", "pct_steps": [3, 5, 7, 9],
                "big_window_sec": 60, "big_value": 50_000_000, "big_cooldown_sec": 180,
                # 大額成交門檻＝近5日均成交值 × big_ratio，夾在 big_min～big_max；沒有均值時用 big_value
                "big_ratio": 0.05, "big_min": 30_000_000, "big_max": 500_000_000,
                # 委買／委賣大單門檻＝近5日均成交值 × wall_ratio，夾在 wall_min～wall_max
                "wall_ratio": 0.03, "wall_min": 20_000_000, "wall_max": 1_000_000_000, "wall_cooldown_sec": 600,
                # 盤中策略（做多候選）
                "close_auction_min": 265, "last_entry_min": 240,   # 13:25 收盤集合競價、13:00 後不發新進場
                "orb_min": 5, "orb_far_pct": 2.0, "strat_start": "09:10", "vol_burst": 1.5, "n_rise_pct": 2.0, "n_pull_pct": 1.0,
                "vwap_band_pct": 0.3, "vwap_go_pct": 0.8, "vwap_cooldown_sec": 1200, "open_vol_min": 15, "open_vol_ratio": 0.2,
                "limit_near_pct": 2.0,
                # 紀律下單：進場要技術確認（均價線、紅K、不追價）、半路保本、到目標出一半＋移動停利
                "confirm_vwap": True, "confirm_open": True, "chase_max_pct": 1.0, "be_at": 0.7, "trail_frac": 0.5,  # be_at 對齊結算保本 70%（2026-12-24）
                # 做空訊號
                "short_start_min": 15, "short_burst": 2.0, "ask_bid_ratio": 2.5, "pm_start": "12:00", "pm_bounce_pct": 0.8,
                "pm_turn_pct": 0.4, "crash_pct": 1.5, "crash_sec": 180, "short_cooldown_sec": 900, "chase_pct": 8.0,
                "mkt_open_low_pct": 0.5, "mkt_fade_pct": 0.3,
                # 盤中反彈訊號：加權盤中低點跌幅達 rebound_drop_pct 後，自低點反彈且收復跌幅達門檻 → 分級通知（每級每天一次）
                "rebound": True, "rebound_drop_pct": 2.0,
                "rebound_levels": [[0.6, 25, "初步反彈"], [1.2, 50, "強勢反彈"], [2.0, 80, "接近翻紅"]],  # 2026-12-23 降門檻：原1%/35%連兩大跌日皆未達（今日收盤反彈僅0.02%本就不該觸發）
                # 全市場大單打入（收錄清單、約每分鐘一輪）：成交值 ≥ 近5日均成交值 × flow_ratio（夾在 flow_min～flow_max，以 60 秒計）
                "flow": True, "flow_ratio": 0.05, "flow_min": 30_000_000, "flow_max": 500_000_000, "flow_start_min": 5,
                "flow_pct_min": 1.0, "flow_pct_max": 7.5, "flow_cooldown_sec": 1800, "flow_max_per_code": 3, "flow_max_lines": 8,
                "flow_cost_pct": 0.35, "flow_stop_pct": 3.0,   # 大單打入評估停損下限 -3%（2026-12-19 核准，比照模擬帳戶）
                # 盤中選股訊號（量比＋主動買賣比，收錄清單、約每分鐘一輪）：09:10～12:30，近 5 分鐘量比 ≥ pick_ratio、
                # 主動買（外盤）占 ≥ pick_share、漲 1%～8%、在開盤價之上 → 強；主動賣占 ≥ pick_share、跌幅對稱、在開盤價之下、可當沖 → 弱。每檔每天一次。
                "pick": True, "pick_start_min": 10, "pick_end_min": 210, "pick_pct_min": 1.0, "pick_pct_max": 8.0,
                "pick_ratio": 3.0, "pick_share": 0.65, "pick_short_max_drop": 3.0, "pick_short_idx_drop": 2.0, "pick_short_idx_up": 0.5, "pick_win_sec": 300, "pick_event": True, "pick_known_min": 0.3, "pick_max_lines": 8,
                # 大單連買／連賣：每次更新（約每分鐘）看最近 streak_window_sec 秒，同一檔有 streak_n 次大額成交且同方向（外盤連買／內盤連賣）
                # → 通知並標時段（開盤 <30 分、尾盤 ≥13:00、其餘盤中）；用同樣的密度連到 streak_again 次（5 次＝5 分鐘內）再通知一次
                "streak": True, "streak_window_sec": 180, "streak_n": 3, "streak_again": 5, "streak_cooldown_sec": 1800,
                "streak_max_per_code": 3, "streak_open_min": 30, "streak_close_min": 240,
                # 開盤內外盤比觀察（2026-12-19 核准，先記錄不計分、不推播）：09:00～09:04 累計推估外盤佔比
                # ≥ ob_share、單輪外盤成交值 ≥ 大單門檻 × ob_big_ratio（特大買單跡象）、累計成交值 ≥ 近5日均成交值
                # × ob_vol_ratio（量能大）→ 記 ob_ratio 事件，收盤 flow_eval 算到收盤結果。MIS 無真內外盤量，
                # 方向推估同盤中選股（成交價對上一輪委買賣價），是替代指標不是真內外盤。
                "ob": True, "ob_end_min": 4, "ob_share": 0.65, "ob_known_min": 0.3,
                "ob_big_ratio": 0.5, "ob_vol_ratio": 0.02,
                "watch": [], "near_pct": 0.5, "price_alerts": [], "pivot_cooldown_sec": 1800,
                "max_failures": 20, "report_every_min": 30}
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15",
      "Accept-Language": "zh-TW,zh;q=0.9", "Referer": "https://mis.twse.com.tw/stock/index?lang=zhHant"}


def live_cfg(cfg):
    lc = {**LIVE_DEFAULT, **cfg.get("live", {})}
    return {k: list(v) if isinstance(v, list) else v for k, v in lc.items()}   # 清單複製一份：price_alerts 會在執行中追加，不能改到預設值


def num(x):
    try:
        v = float(str(x).replace(",", ""))
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def last_trade(m):
    """收盤後取當天最後一筆真實成交價：沒成交的那一刻 z 是「-」，要往 pz、trade.z 找；今天沒成交回 None。"""
    tr = m.get("trade") if isinstance(m.get("trade"), dict) else {}
    return num(m.get("z")) or num(m.get("pz")) or num(tr.get("z"))


TRADE_FRESH_SEC = 600   # trade.z 新鮮度守門：成交超過 10 分鐘前就不當即時價觸發（見 parse_msg）


def _hms_sec(s):
    """'HH:MM:SS' → 當日秒數；格式不對回 None。"""
    try:
        h, mi, sec = (int(x) for x in str(s).split(":"))
        return h * 3600 + mi * 60 + sec
    except (TypeError, ValueError):
        return None


def parse_msg(m):
    """MIS 單檔回應 → 統一欄位。z=成交價（尚未成交是 '-'），v=累計成交量（張）。"""
    bids = [num(x) for x in str(m.get("b", "")).split("_") if x]
    asks = [num(x) for x in str(m.get("a", "")).split("_") if x]
    bsz = [num(x) for x in str(m.get("g", "")).split("_") if x]   # 委買張數（對應 b）
    asz = [num(x) for x in str(m.get("f", "")).split("_") if x]   # 委賣張數（對應 a）
    z, est = num(m.get("z")), False
    if z is None:   # 這一刻沒有新成交時 z 是「-」，pz 仍是最近一筆真實成交價
        z = num(m.get("pz"))
    if z is None:
        # 薄量上櫃股多數輪次 z/pz 都是「-」，最近一筆真實成交在 trade.z（2026-12-28 7751
        # 開盤已越過進場、盤中穿目標卻無觸發，根源在此）。trade.z 是真成交、可觸發；
        # 但成交太舊（報價時間 m.t 減 trade.t 超過 TRADE_FRESH_SEC）就不當即時價，
        # 避免監控中斷／重啟後拿舊成交價誤判進場確認。正常輪詢間隔遠小於 10 分鐘
        # （12/28 掃描最長間隔 279 秒），成交後第一輪成功輪詢就會觸發，不會重演漏觸發。
        tr = m.get("trade") if isinstance(m.get("trade"), dict) else {}
        tz_ = num(tr.get("z"))
        qt, tt = _hms_sec(m.get("t")), _hms_sec(tr.get("t"))
        if tz_ is not None and not (qt is not None and tt is not None and qt - tt > TRADE_FRESH_SEC):
            z = tz_
    if z is None and bids and asks and bids[0] and asks[0]:
        z, est = (bids[0] + asks[0]) / 2, True  # 這一刻沒有成交價：用最佳買賣價中間價（只當參考，不觸發價格通知）
    return {"code": m.get("c"), "name": m.get("n", ""), "z": z, "est": est, "y": num(m.get("y")), "o": num(m.get("o")),
            "h": num(m.get("h")), "l": num(m.get("l")), "v": int(num(m.get("v")) or 0),
            "t": m.get("t", ""), "tlong": m.get("tlong"),
            "book": {"bid": list(zip(bids, bsz)), "ask": list(zip(asks, asz))}}


def best(q):
    """最佳一檔委買（bb）、委賣（ba）價；沒有掛單或市價（0）是 None。"""
    bk = q.get("book") or {}
    return {k: bk[side][0][0] or None if bk.get(side) else None for k, side in (("bb", "bid"), ("ba", "ask"))}


class Monitor:
    """純邏輯、不連網：餵進即時資料，吐出要通知的訊息。方便離線測試。"""

    def __init__(self, targets, lc):
        self.lc, self.T = lc, targets          # targets: {code: {name, side, entry, stop, target, ex}}
        self.sent, self.state, self.events = set(), {}, []
        self.observed = {"long": 0, "short": 0}   # 候選先只觀察：沒推播的進出場提醒則數
        self.pa_seen, self.pivot_last = set(), {}   # 到價基準（開盤已越過不推）／P 樞紐反向冷卻
        self.ustate, self.uinfo = {}, {}       # 全市場掃描：每檔狀態／基本資料（均成交值、可否當沖、是否排除）
        self.index = None                      # 加權指數（MIS 的 t00）；拿不到就不判斷大盤
        self.otc = None                        # 櫃買指數（MIS 的 o00）
        self.fut = None                        # 台指期近月即時報價（期交所 API）
        self.fut_ticks = []                    # 台指期 1 分 K：[HHMM, 價, 量]
        self._fut_vol = 0                      # 上一筆累計量（算每分鐘量用）
        self.quotes = {}                       # 即時股價（監控名單＋網站收錄全清單）：{code: {p, chg, o, h, l, v, t}}
        self.pstat = {}                        # 盤中選股診斷：各條件擋掉幾次（寫進偵錯報告）
        self.rb, self.rb_new = {}, []         # 跌深好股名單與這一輪碰到的價位（rebound.hits）
        self.rb_only, self.rb_seen = set(), set()   # 不在收錄清單、只為跌深好股提醒而抓報價的代號／今天真的拿到報價的跌深好股
        self.rebound_info = None               # 盤中反彈狀態（寫進 live_events 供網站顯示）
        self.seal = {}                         # 封板追蹤（影子）：{code:{sealTime,openCnt,sealed}}
        self.prof = {}                         # 同時段量能基準 {code: [每分鐘前 5 分鐘平均量（張）]}（load_profiles）

    def feed_quote(self, q):
        """只記錄即時報價（網站顯示用），不觸發通知。"""
        z, y = q.get("z"), q.get("y")
        if q.get("code") and z and y:
            prev = self.quotes.get(q["code"]) or {}
            self.quotes[q["code"]] = {"p": z, "chg": round((z - y) / y * 100, 2),
                                      "o": q.get("o"), "h": q.get("h"), "l": q.get("l"),
                                      "v": q.get("v"), "t": q.get("t", ""),
                                      **({"vwap": prev["vwap"]} if prev.get("vwap") else {})}

    def flow(self, q, now_ts):
        """全市場大單打入：收錄清單（非監控名單）每輪比較累計量增量。
        大額成交＋外盤（成交價 ≥ 上一輪委賣價）＋漲 1%～7.5%＋在開盤價之上 → 多方訊號；反之 → 空方訊號。
        只是盤中選股的提示（未回測）：每則記下訊號價，收盤後自動算到收盤的結果，累積後再評估。"""
        self.feed_quote(q)
        code, z, y, lc = q.get("code"), q.get("z"), q.get("y"), self.lc
        if not code or not z or not y:
            return None
        # 盤中 MIS 大多數時刻 z 是「-」（est＝用買賣中間價）：量（累計）仍準，照樣記錄，
        # 否則每檔一天只剩十幾筆、增量間隔超過 150 秒被丟掉；價格用最近一筆真實成交價
        est = q.get("est")
        u = self.ustate.setdefault(code, {})
        if not est:
            u["lz"] = z
        elif u.get("lz"):
            z = u["lz"]
        hm_ = datetime.fromtimestamp(now_ts, TZ).strftime("%H%M")
        if q.get("o"):
            u.setdefault("bars", {})[hm_] = [z, q.get("v")]      # 1 分 K（只取樣收盤價與累計量，供之後回測）
        prev, u["prev"] = u.get("prev"), {"v": q["v"], "z": z, "ts": now_ts, **best(q)}
        mins = self._mins(now_ts)
        if (est or not lc["flow"] or not prev or not prev["v"] or q["v"] <= prev["v"] or mins < lc["flow_start_min"]
                or mins >= lc["last_entry_min"] or now_ts - prev["ts"] > 150):
            return None
        info = self.uinfo.get(code) or {}
        if info.get("x"):
            return None   # 處置／注意等排除股不發
        dt = max(15.0, now_ts - prev["ts"])
        val = (q["v"] - prev["v"]) * 1000 * z
        thr = self._flow_thr(info.get("avgVal"))
        if val < thr * dt / 60:
            return None
        side = self._side(z, {"ba": prev["ba"], "bb": prev["bb"], "z": prev["z"]})
        pct, o = (z - y) / y * 100, q.get("o") or z
        if side > 0 and lc["flow_pct_min"] <= pct <= lc["flow_pct_max"] and z >= o:
            kind = "long"
        elif side < 0 and -lc["flow_pct_max"] <= pct <= -lc["flow_pct_min"] and z <= o and info.get("dt", True) and not info.get("dts"):
            kind = "short"
        else:
            return None
        if now_ts - u.get("last", -1e9) < lc["flow_cooldown_sec"] or u.get("n", 0) >= lc["flow_max_per_code"]:
            return None
        u["last"], u["n"] = now_ts, u.get("n", 0) + 1
        name = q.get("name") or info.get("name") or ""
        self._event(now_ts, type="flow", code=code, name=name, side=kind, val=round(val), z=z, pct=round(pct, 2), sec=round(dt))
        return (kind, f"{'🟥做多' if kind == 'long' else '🟩做空'} {code} {name} 進場參考 {z:g}（{pct:+.1f}%）"
                      f"參考停損 {z * (0.97 if kind == 'long' else 1.03):g}（-3%）・{round(dt)}秒成交 {val / 1e8:.2f} 億")

    def streak(self, q, now_ts):
        """大單連買／連賣：每次更新（約 1 分鐘）成交值達標且方向相同算一次，最近 3 分鐘內有 streak_n 次
        → 通知，標明時段（開盤／盤中／尾盤）；5 分鐘內有 streak_again 次再通知一次。
        2026-12-30 使用者改成看最近 3 分鐘：以前不限時間、中間沒大單也不歸零，隔 26 分鐘、甚至一個多小時的三筆也會寫成「連買」。
        未回測提示：記下訊號價，收盤後 flow_eval("streak") 算到收盤結果。"""
        lc, code, z, y = self.lc, q.get("code"), q.get("z"), q.get("y")
        if not lc.get("streak") or not code or not z or not y:  # est 不擋：MIS 多數時刻 z="-"，擋掉等於幾乎不跑（0觸發根源，2026-12-23）
            return None
        u = self.ustate.setdefault(code, {})
        if q.get("est") and u.get("lz"):
            z = u["lz"]   # 用最近一筆真實成交價判方向（同 flow）
        prev, u["stk_prev"] = u.get("stk_prev"), {"v": q["v"], "z": z, "ts": now_ts, **best(q)}
        mins = self._mins(now_ts)
        if not prev or q["v"] <= prev["v"] or now_ts - prev["ts"] > 150 or mins < 0 or mins >= 270:
            return None
        info = self.uinfo.get(code) or {}
        if info.get("x"):
            return None
        dt = max(15.0, now_ts - prev["ts"])
        val = (q["v"] - prev["v"]) * 1000 * z
        thr = self._flow_thr(info.get("avgVal"))
        # 每次至少達門檻 25% 才計入（2026-12-23），時間內同方向累計達門檻 70% 才通知；中間沒大單不歸零，但超過時間就不算
        side = self._side(z, {"ba": prev["ba"], "bb": prev["bb"], "z": prev["z"]}) if val >= thr * 0.25 * dt / 60 else 0
        if not side:
            return None
        n1, n2, win = lc["streak_n"], lc["streak_again"], lc["streak_window_sec"]
        st = u.setdefault("stk", {"side": 0, "rows": [], "sent": 0, "near": False})
        if side != st["side"] or (st["rows"] and now_ts - st["rows"][-1][0] > win):   # 換方向，或上一次大單已經太久：重新算
            st.update(side=side, rows=[], sent=0, near=False)
        st["rows"] = (st["rows"] + [(now_ts, val)])[-n2:]

        def total(n):
            """最近 n 次大單都在時間內（3 次＝3 分鐘、5 次＝5 分鐘）就回累計成交值，不然 0。"""
            rows = st["rows"][-n:]
            return sum(r[1] for r in rows) if len(rows) == n and now_ts - rows[0][0] <= win * n / n1 else 0
        if total(2) >= thr * 0.5 and not st["near"]:
            st["near"] = True   # 接近觸發記錄（網站/檢討看門檻是否合理，不推播）
            self._event(now_ts, type="streak_near", code=code, name=q.get("name") or info.get("name") or "",
                        side="long" if side > 0 else "short", n=2, val=round(total(2)), thr=round(thr), z=z)
        hit = next((n for n in (n2, n1) if st["sent"] < n and total(n) >= thr * 0.7), 0)
        if not hit:
            return None
        if hit == n1 and (now_ts - u.get("stk_last", -1e9) < lc["streak_cooldown_sec"]
                          or u.get("stk_cnt", 0) >= lc["streak_max_per_code"]):
            return None   # 冷卻／每日上限只擋新的一串；同一串連到 again 次的升級通知照發
        pct = (z - y) / y * 100
        if (side > 0 and pct > 9.0) or (side < 0 and pct < -9.0):
            return None   # 已接近漲跌停，連買連賣多半是鎖單，不追
        st["sent"], cum = hit, total(hit)
        if hit == n1:
            u["stk_last"], u["stk_cnt"] = now_ts, u.get("stk_cnt", 0) + 1
        phase = "開盤" if mins < lc["streak_open_min"] else "尾盤" if mins >= lc["streak_close_min"] else "盤中"
        kind = "long" if side > 0 else "short"
        name = q.get("name") or info.get("name") or ""
        self._event(now_ts, type="streak", code=code, name=name, side=kind, phase=phase, n=hit,
                    val=round(cum), z=z, pct=round(pct, 2))
        return (kind, f"{'🔥' if side > 0 else '🧊'}{phase}大單連{'買（做多）' if side > 0 else '賣（做空）'} {code} {name} 進場參考 {z:g}（{pct:+.1f}%）"
                      f"參考停損 {z * (0.97 if side > 0 else 1.03):g}（-3%）・{win * hit // n1 // 60} 分鐘內連 {hit} 次累計 {cum / 1e8:.2f} 億")

    def seal_track(self, q, now_ts):
        """封板品質影子（2026-12-24）：全天記錄首次封板時間與開板次數，不推播、不改通知。
        盤後 overnight.enrich_shadow 讀 live_events.seal 合成品質分。"""
        code, z, y = q.get("code"), q.get("z"), q.get("y")
        if not code or not z or not y or q.get("est"):
            return None
        pct = (z - y) / y * 100
        if abs(pct) < 8.5 and code not in self.seal:
            return None
        st = self.seal.setdefault(code, {"sealTime": None, "openCnt": 0, "sealed": False})
        now_sealed = abs(pct) >= 9.4
        if now_sealed and not st["sealed"]:
            if st["sealTime"] is None:
                st["sealTime"] = datetime.fromtimestamp(now_ts, TZ).strftime("%H:%M")
            else:
                st["openCnt"] += 1   # 曾封板打開後再封回
        st["sealed"] = now_sealed
        return st

    def overnight_entry(self, q, now_ts):
        """隔日沖點位進場通知：12:00 後監測，強勢漲停/跌停且盤中曾打開（買得到）→ 通知進場價（2026-12-21 使用者改定，原 13:00）。"""
        code, z, y = q.get("code"), q.get("z"), q.get("y")
        if not code or not z or not y or q.get("est"):
            return None
        if self._mins(now_ts) < 180:  # 12:00 後才通知（_mins 自 09:00 起算，12:00=180）
            return None
        pct = (z - y) / y * 100
        bk = q.get("book") or {}
        ask_sz = sum(sz or 0 for _, sz in bk.get("ask", []))
        bid_sz = sum(sz or 0 for _, sz in bk.get("bid", []))
        has_book = bool(bk.get("ask") or bk.get("bid"))
        kind, note = None, ""
        if pct >= 9.4 and q.get("l") and q["l"] < z * 0.985:
            if has_book and ask_sz <= 0:
                return None   # 漲停鎖死委賣0，買不到不推
            kind = "強勢漲停・隔日沖進場"
            note = "" if has_book else "（委買賣資料不足，依曾打開初篩）"
        elif pct <= -9.4 and q.get("h") and q["h"] > z * 1.015:
            if has_book and bid_sz <= 0:
                return None   # 跌停鎖死委買0，借不到/賣不掉不推
            kind = "跌停放空・隔日沖進場（未驗證、需確認融券）"
            note = "" if has_book else "（委買賣資料不足，依曾打開初篩）"
        if not kind or ("on_entry", code) in self.sent:
            return None
        self.sent.add(("on_entry", code))
        self._event(now_ts, type="on_entry", code=code, name=q.get("name", ""), side="long" if pct > 0 else "short", z=z, pct=round(pct, 2), book=has_book)
        return (q.get("v") or 0) * z, f"🌙 {'🟥做多' if pct > 0 else '🟩做空'} {code} {q.get('name','')} {kind}：進場價 {z:g}（{pct:+.2f}%），收盤進場、隔日開盤出{note}", "long" if pct > 0 else "short"

    def pick(self, q, now_ts):
        """盤中選股訊號（量比＋主動買賣比＋剛發生的突破）：
        每輪（約 1 分鐘）把成交量增量依上一輪最佳買賣價分成外盤（主動買）／內盤（主動賣）；
        量比＝近 5 分鐘成交量 ÷ 近 5 日「同一時段」5 分鐘平均量（load_profiles；沒有就用近 5 日均成交值 ÷ 54）。
        強：量比 ≥ pick_ratio、主動買占 ≥ pick_share、漲 pick_pct_min～pick_pct_max、在開盤價之上，
            而且這一輪「剛創當日新高」（pick_event；不是早就在高點附近）；
        弱：對稱（剛破當日新低、可當沖）。每檔每天一次（未回測，收盤後自動算到收盤的結果）。"""
        lc, code, z, y = self.lc, q.get("code"), q.get("z"), q.get("y")
        zq = z
        if not lc.get("pick") or not code or not z or not y or not q.get("v"):
            return None
        u = self.ustate.setdefault(code, {})
        est = q.get("est")   # 這一刻沒成交：量照記（方向算不明），價格用最近一筆真實成交價
        ps = self.pstat
        ps["quotes"], ps["est"] = ps.get("quotes", 0) + 1, ps.get("est", 0) + (1 if est else 0)
        if not est:
            u["pz"] = z
        elif u.get("pz"):
            z = u["pz"]
        prev, u["pk"] = u.get("pk"), {"v": q["v"], "z": z, "ts": now_ts, "h": q.get("h"), "l": q.get("l"), **best(q)}
        ab = u.setdefault("ab", [])
        if prev and q["v"] > prev["v"] and now_ts - prev["ts"] <= 150:
            ab.append((now_ts, q["v"] - prev["v"], (q["v"] - prev["v"]) * 1000 * z, self._est_side(zq, prev) if est else self._side(z, prev)))
        win = lc["pick_win_sec"]
        while ab and ab[0][0] <= now_ts - win:
            ab.pop(0)
        mins = self._mins(now_ts)
        info = self.uinfo.get(code) or {}
        if (not lc["pick_start_min"] <= mins < lc["pick_end_min"] or info.get("x") or u.get("picked")
                or not q.get("o") or len(ab) < 2 or not prev):
            return None
        base = (self.prof.get(code) or [None] * 271)[min(270, max(0, int(mins)))]
        if base:
            ratio, basis = sum(a[1] for a in ab) / base, "同時段"
        elif info.get("avgVal"):
            ratio, basis = sum(a[2] for a in ab) / (info["avgVal"] / (270 * 60 / win)), "均量"
        else:
            return None
        if ratio < lc["pick_ratio"]:
            return None
        ps["ratio_ok"] = ps.get("ratio_ok", 0) + 1
        buy, sell = sum(a[2] for a in ab if a[3] > 0), sum(a[2] for a in ab if a[3] < 0)
        if buy + sell <= 0 or buy + sell < lc.get("pick_known_min", 0.3) * sum(a[2] for a in ab):
            ps["unknown_side"] = ps.get("unknown_side", 0) + 1
            return None   # 判得出方向的量太少，主動買賣比不可靠
        share = buy / (buy + sell)
        pct, o = (z - y) / y * 100, q["o"]
        ev = lc.get("pick_event", True)
        new_hi = bool(q.get("h") and prev.get("h") and q["h"] > prev["h"] and z >= q["h"] * 0.997)
        new_lo = bool(q.get("l") and prev.get("l") and q["l"] < prev["l"] and z <= q["l"] * 1.003)
        if share >= lc["pick_share"] and lc["pick_pct_min"] <= pct <= lc["pick_pct_max"] and z > o and (new_hi or not ev):
            kind, sh = "long", share
        elif (1 - share) >= lc["pick_share"] and -lc.get("pick_short_max_drop", 3.0) <= pct <= -lc["pick_pct_min"] and z < o \
                and (new_lo or not ev) and info.get("dt", True) and not info.get("dts") \
                and not self._idx_deep_drop(lc.get("pick_short_idx_drop", 2.0)) \
                and not self._idx_uptrend(lc.get("pick_short_idx_up", 0.5)):
            kind, sh = "short", 1 - share
        else:
            up = lc["pick_pct_min"] <= pct <= lc["pick_pct_max"] and z > o
            dn = -lc["pick_pct_max"] <= pct <= -lc["pick_pct_min"] and z < o
            why = ("no_event" if (up and share >= lc["pick_share"]) or (dn and 1 - share >= lc["pick_share"])
                   else "share" if up or dn else "pct_open")
            ps[why] = ps.get(why, 0) + 1
            return None
        u["picked"] = True
        name = q.get("name") or info.get("name") or ""
        self._event(now_ts, type="pick", code=code, name=name, side=kind, z=z, pct=round(pct, 2),
                    ratio=round(ratio, 1), share=round(sh * 100), basis=basis)
        return (kind, f"{'🟥做多' if kind == 'long' else '🟩做空'} {code} {name} 進場參考 {z:g}（{pct:+.1f}%）"
                      f"參考停損 {z * (0.97 if kind == 'long' else 1.03):g}（-3%）・{'剛創新高' if kind == 'long' else '剛破新低'}，量比 {ratio:.1f}（{basis}）、主動{'買' if kind == 'long' else '賣'} {sh * 100:.0f}%")

    def ob_ratio(self, q, now_ts):
        """開盤內外盤比觀察（2026-12-19 核准，先記錄不計分、不推播）：
        09:00～09:04 每輪（約 1 分鐘）把成交量增量依上一輪最佳買賣價分成外盤（主動買）／內盤（主動賣）累計，
        09:04 後第一輪結算：外盤佔比 ≥ ob_share、單輪外盤成交值達特大買單門檻、量能夠大 → 記 ob_ratio 事件。
        MIS 沒有真內外盤量，這是推估的替代指標；開盤集合競價量無前一輪基準、不計入。
        只回傳事件（或 None），不產生 Discord 訊息；收盤後 flow_eval("ob_ratio") 算到收盤結果進訊號績效。"""
        lc, code, z, y = self.lc, q.get("code"), q.get("z"), q.get("y")
        if not lc.get("ob") or not code or not z or not y or not q.get("v"):
            return None
        u = self.ustate.setdefault(code, {})
        est, zq = q.get("est"), z
        if not est:
            u["obpz"] = z
        elif u.get("obpz"):
            z = u["obpz"]
        mins = self._mins(now_ts)
        prev, u["ob_prev"] = u.get("ob_prev"), {"v": q["v"], "z": z, "ts": now_ts, "mins": mins, **best(q)}
        ob = u.setdefault("ob", {"buy": 0.0, "sell": 0.0, "unk": 0.0, "big": 0.0, "done": False})
        if (prev and prev["mins"] >= 0 and q["v"] > prev["v"] and now_ts - prev["ts"] <= 150
                and mins <= lc["ob_end_min"] and not ob["done"]):
            val = (q["v"] - prev["v"]) * 1000 * z
            side = self._est_side(zq, prev) if est else self._side(z, prev)
            if side > 0:
                ob["buy"] += val
                ob["big"] = max(ob["big"], val)
            elif side < 0:
                ob["sell"] += val
            else:
                ob["unk"] += val
        if ob["done"] or not lc["ob_end_min"] <= mins <= lc["ob_end_min"] + 2:
            return None
        ob["done"] = True   # 每檔每天只結算一次；太晚才啟動（>09:06）不補算，資料不完整
        info = self.uinfo.get(code) or {}
        known, total = ob["buy"] + ob["sell"], ob["buy"] + ob["sell"] + ob["unk"]
        if info.get("x") or total <= 0 or known < lc.get("ob_known_min", 0.3) * total:
            return None   # 排除股／無量／判得出方向的量太少 → 不觸發
        share = ob["buy"] / known
        thr = self._flow_thr(info.get("avgVal"))
        if share < lc["ob_share"] or ob["big"] < thr * lc["ob_big_ratio"]:
            return None
        if total < (info.get("avgVal") or 0) * lc["ob_vol_ratio"]:
            return None   # 量能不夠大
        pct = (z - y) / y * 100
        name = q.get("name") or info.get("name") or ""
        self._event(now_ts, type="ob_ratio", code=code, name=name, side="long", z=z, pct=round(pct, 2),
                    share=round(share * 100), ratio=round(ob["buy"] / ob["sell"], 2) if ob["sell"] else None,
                    val=round(total), big=round(ob["big"]))
        return self.events[-1]

    def flow_eval(self, etype="flow"):
        """收盤後：每則大單（或盤中選股）訊號從訊號價到最後成交價的報酬（多：收/訊號−1；空：訊號/收−1），扣約 flow_cost_pct 成本。"""
        rows = []
        for e in self.events:
            if e.get("type") != etype or not (self.quotes.get(e["code"]) or {}).get("p"):
                continue
            c = self.quotes[e["code"]]["p"]
            r = (c / e["z"] - 1) * 100 if e["side"] == "long" else (e["z"] / c - 1) * 100
            ret = round(r - self.lc["flow_cost_pct"], 2)
            if etype == "flow":   # 大單打入加停損出場口徑：報酬下限 -flow_stop_pct%（事後收盤價近似，無盤中路徑）
                ret = max(ret, -self.lc.get("flow_stop_pct", 3.0))
            e["close"], e["ret"] = c, ret
            rows.append(e)
        out = {}
        for k in ("long", "short"):
            rs = [e["ret"] for e in rows if e["side"] == k]
            out[k] = {"n": len(rs), "avg": round(sum(rs) / len(rs), 2) if rs else None,
                      "win": round(sum(r > 0 for r in rs) / len(rs) * 100) if rs else None}
        return out

    def thr(self, code, kind):
        """大額成交（kind=big）／大掛單（kind=wall）門檻：依該檔近5日均成交值調整。"""
        lc, avg = self.lc, (self.T.get(code) or {}).get("avgVal")
        if not avg:
            return lc["big_value"]
        return min(lc[kind + "_max"], max(lc[kind + "_min"], avg * lc[kind + "_ratio"]))

    def _flow_thr(self, avg):
        """全市場大單門檻（每 60 秒成交值）：依該檔近5日均成交值調整。"""
        lc = self.lc
        return min(lc["flow_max"], max(lc["flow_min"], avg * lc["flow_ratio"])) if avg else lc["big_value"]

    def _event(self, now_ts, **kv):
        self.events.append({"t": datetime.fromtimestamp(now_ts, TZ).strftime("%H:%M:%S"), **kv})

    def feed_fut(self, q, ts):
        """台指期報價 → 更新即時價與 1 分 K（同分鐘覆蓋、量用累計量差）。"""
        if not q or not q.get("last"):
            return
        self.fut = q
        self.fut_sess = q.get("sess", "day")
        hm = datetime.fromtimestamp(ts, TZ).strftime("%H%M")
        vol = q.get("vol") or 0
        dvol = max(0, vol - self._fut_vol) if self._fut_vol else 0
        self._fut_vol = vol
        if self.fut_ticks and self.fut_ticks[-1][0] == hm:
            self.fut_ticks[-1][1] = q["last"]
            self.fut_ticks[-1][2] += dvol
        else:
            self.fut_ticks.append([hm, q["last"], dvol])

    def index_block(self, ts):
        """寫進 live_events.json 的即時指數區塊（網站即時更新用）。"""
        pick = lambda q: ({k: q.get(k) for k in ("z", "y", "o", "h", "l", "t")} if q else None)
        fut = None
        if self.fut:
            fut = {k: self.fut.get(k) for k in ("name", "last", "ref", "diff", "rate", "time")}
            if fut.get("diff") is None and fut.get("last") and fut.get("ref"):
                fut["diff"] = round(fut["last"] - fut["ref"], 1)
                fut["rate"] = round(fut["diff"] / fut["ref"] * 100, 2)
            fut["sess"] = getattr(self, "fut_sess", "day")
            fut["ticks"] = self.fut_ticks[-900:]
        return {"ts": datetime.fromtimestamp(ts, TZ).strftime("%H:%M:%S"),
                "twse": pick(self.index), "tpex": pick(self.otc), "fut": fut,
                "rebound": self.rebound_info}

    def _idx_deep_drop(self, pct):
        """指數盤中跌幅是否已逾 pct%（跌深不追空用；無指數資料回 False）。"""
        ix = self.index or {}
        z, y = ix.get("z"), ix.get("y")
        return bool(z and y and (z - y) / y * 100 <= -pct)

    def _idx_uptrend(self, pct):
        """指數當日漲幅是否已逾 pct%（多頭盤不選空用，2026-12-19 核准；
        指數無量、算不出均價線，以漲幅作趨勢替代；無指數資料回 False）。"""
        ix = self.index or {}
        z, y = ix.get("z"), ix.get("y")
        return bool(z and y and (z - y) / y * 100 > pct)

    def mkt(self):
        """大盤狀態：開低／開高走低（沒有指數資料時都是 False）。"""
        ix = self.index or {}
        z, y, o = ix.get("z"), ix.get("y"), ix.get("o")
        if not (z and y and o):
            return {"open_low": False, "fade": False}
        return {"open_low": o <= y * (1 - self.lc["mkt_open_low_pct"] / 100),
                "fade": o > y and z <= o * (1 - self.lc["mkt_fade_pct"] / 100)}

    def rb_check(self, q, now_ts):
        """跌深好股到支撐／跌破／突破：用本來就抓到的報價比對，不另外連線；13:25 後的集合競價不算。"""
        r = self.rb.get(q.get("code"))
        if r and 0 <= self._mins(now_ts) < self.lc["close_auction_min"]:
            if q.get("z") and q.get("y") and not q.get("est"):
                self.rb_seen.add(q["code"])
            self.rb_new += rebound_list.hits(r, q, self.sent)

    def rb_status(self):
        """跌深好股今天有幾檔拿到報價；沒拿到的列出來（沒報價就不可能到價提醒）。"""
        miss = [f"{c} {r.get('name', '')}".strip() for c, r in self.rb.items() if c not in self.rb_seen]
        return {"要盯": len(self.rb), "有報價": len(self.rb) - len(miss), "只為提醒加抓": len(self.rb_only), "沒報價": miss}

    def rebound(self, ts):
        """盤中大跌後反彈訊號：低點跌幅夠深、自低點反彈幅度與收復比例達門檻 → 分級通知，每級每天一次。
        回傳要推播的文字 list；狀態存 self.rebound_info 供網站顯示。"""
        lc, ix = self.lc, self.index or {}
        z, y, lo = ix.get("z"), ix.get("y"), ix.get("l")
        if not lc.get("rebound", True) or not (z and y and lo) or lo >= y:
            return []
        drop = (lo / y - 1) * 100                      # 盤中低點跌幅（負值）
        bounce = (z / lo - 1) * 100                    # 自低點反彈 %
        recover = (z - lo) / (y - lo) * 100            # 收復跌幅比例 %
        level = 0
        if drop <= -lc["rebound_drop_pct"]:
            for i, (b, r, _name) in enumerate(lc["rebound_levels"], 1):
                if bounce >= b and recover >= r:
                    level = i
        name = lc["rebound_levels"][level - 1][2] if level else None
        self.rebound_info = {"level": level, "name": name, "low": lo, "drop": round(drop, 2),
                             "bounce": round(bounce, 2), "recover": round(recover), "z": z}
        out = []
        for i in range(1, level + 1):
            if ("rebound", i) in self.sent:
                continue
            self.sent.add(("rebound", i))
            nm = lc["rebound_levels"][i - 1][2]
            up = sum(1 for q in self.quotes.values() if (q.get("chg") or 0) > 0)
            dn = sum(1 for q in self.quotes.values() if (q.get("chg") or 0) < 0)
            breadth = f"；收錄清單上漲 {up}／下跌 {dn}" if up + dn >= 50 else ""
            fut = ""
            if self.fut and self.fut.get("last") and self.fut.get("ref"):
                fut = f"；台指期 {self.fut['last']:,.0f}（{(self.fut['last']/self.fut['ref']-1)*100:+.2f}%）"
            out.append(f"📈 盤中反彈訊號（{nm}・做多觀察）：加權 {z:,.0f}，盤中低點 {lo:,.0f}（{drop:.2f}%）"
                       f"→ 自低點反彈 +{bounce:.2f}%、已收復跌幅 {recover:.0f}%{breadth}{fut}")
            self._event(ts, type="rebound", level=i, name=nm, z=z, low=lo,
                        drop=round(drop, 2), bounce=round(bounce, 2), recover=round(recover))
        return out

    @staticmethod
    def _side(z, st):
        """內外盤：成交價 ≥ 上一刻委賣價＝外盤（買方主動）、≤ 委買價＝內盤（賣方主動）；
        介於中間才看價格漲跌，價格沒變＝不明（不再沿用上一筆方向，避免整窗都算同一邊）。"""
        if st.get("ba") and z >= st["ba"]:
            return 1
        if st.get("bb") and z <= st["bb"]:
            return -1
        if st.get("z") is not None and z != st["z"]:
            return 1 if z > st["z"] else -1
        return 0

    @staticmethod
    def _est_side(mid, st):
        """這一刻沒成交（只有買賣價）：中間價已越過上一輪委賣價＝買方吃掉賣單；跌破上一輪委買價＝賣方；否則不明。"""
        if st.get("ba") and mid >= st["ba"]:
            return 1
        if st.get("bb") and mid <= st["bb"]:
            return -1
        return 0

    def _mins(self, now_ts):
        now = datetime.fromtimestamp(now_ts, TZ)
        return (now.hour * 60 + now.minute) - 9 * 60

    def _burst(self, st, now_ts, recent):
        """近一個視窗的成交值 ÷ 開盤以來每個視窗的平均成交值。"""
        mins = self._mins(now_ts)
        per_win = (st["pv"] * 1000 / max(1.0, mins * 60 / self.lc["big_window_sec"])) if st.get("pv") and mins > 0 else None
        return recent / per_win if per_win else None

    def _st(self, code):
        return self.state.setdefault(code, {"v": None, "z": None, "ts": None, "dir": 0, "win": deque(), "last_big": -1e9, "seen": False})

    def open_rvol(self, q, now_ts):
        """開盤 RVOL 影子（2026-12-24 追加）：09:05 後第一輪，累計量 pace 對近5日均量。
        rvol = (累計張數×1000/近5日均量股數)×(270/開盤分鐘)；只記錄事件不推播、不改進場。"""
        code, t = q.get("code"), self.T.get(q.get("code")) or {}
        mins = self._mins(now_ts)
        if t.get("side") not in ("long", "short") or not (5 <= mins <= 8):
            return None
        st = self._st(code)
        if st.get("openRvolDone") or not q.get("v") or not t.get("avgVol5"):
            return None
        st["openRvolDone"] = True
        rvol = (q["v"] * 1000 / t["avgVol5"]) * (270 / max(mins, 1))
        self._event(now_ts, type="open_rvol", code=code, name=t.get("name") or q.get("name", ""),
                    side=t["side"], z=q.get("z"), rvol=round(rvol, 2), mins=mins)
        return self.events[-1]

    def feed(self, q, now_ts):
        code, z, y = q["code"], q["z"], q["y"]
        self.feed_quote(q)
        self.open_rvol(q, now_ts)   # 開盤 RVOL 影子：只記錄不推播
        if code not in self.T or z is None or not y:
            return []
        t, st, out = self.T[code], self._st(code), []
        if not q.get("est") and q.get("o") and q.get("h") and q.get("l"):   # 收盤時算暫定盤後檢討用
            st["ohlc"] = {"open": q["o"], "high": q["h"], "low": q["l"], "close": z}
            hm = datetime.fromtimestamp(now_ts, TZ).strftime("%H%M")      # 1 分 K（盤後存檔，之後回測停損用）
            b = st.setdefault("bars", {}).get(hm)
            st["bars"][hm] = [b[0], max(b[1], z), min(b[2], z), z, q.get("v")] if b else [z, z, z, z, q.get("v")]
        if self._mins(now_ts) >= self.lc["close_auction_min"]:
            return []   # 13:25 起是收盤集合競價、13:30 一次撮合：不是盤中交易，不再發任何通知
        if t.get("side") == "gap":
            return []   # 開盤跳空單：只記錄行情（網站現價、收盤結算），盤中不發其他通知
        prev_z = st["z"]
        label = f"{code} {t['name'] or q['name']}"
        pct = (z - y) / y * 100
        est = q.get("est", False)
        first = not st["seen"]
        if not est:
            st["seen"] = True
        # 1) 價格觸發（中間價是估的，不拿來觸發，避免沒成交就喊進場）
        side = t.get("side")
        if side == "long" and t.get("openMin") is not None and not est and ("open", code) not in self.sent:
            o = q.get("o") or z    # 開盤濾網：開盤價不在區間就今天不做（不再發進場提醒）
            self.sent.add(("open", code))
            if not (t["openMin"] <= o <= t["openMax"]):
                self.sent.add(("skip", code))
                g = (o - y) / y * 100
                out.append(f"🚫 {label} 開盤 {o:g}（{g:+.2f}%）不在 {t['openMin']:g}～{t['openMax']:g}，今天不做")
        if side in ("long", "short") and t.get("entry") and not est and ("skip", code) not in self.sent:
            lo_side = side == "long"
            hit_entry = z >= t["entry"] if lo_side else z <= t["entry"]
            word = "做多" if lo_side else "做空"
            _np = nf.load_filter().get("nearPct") or self.lc["near_pct"]  # 推播選項可調接近距離
            near = t["entry"] * (1 - _np / 100) if lo_side else t["entry"] * (1 + _np / 100)
            in_near = (near <= z < t["entry"]) if lo_side else (t["entry"] < z <= near)
            late = self._mins(now_ts) >= self.lc["last_entry_min"]   # 13:00 後不提醒新進場（來不及當沖出場）
            if in_near and not late and not any((k, code) in self.sent for k in ("near", "entry", "wait")):
                self.sent.add(("near", code))
                dist = abs(z - t["entry"]) / t["entry"] * 100
                out.append(f"👀 {label} 接近{word}進場價 現價 {z:g}，距進場還差 {dist:.2f}%（{self._plan(t)}）{self._checklist()}")
            if hit_entry and not late and ("entry", code) not in self.sent and ("wait", code) not in self.sent:
                o = q.get("o")
                opened_past = (o >= t["entry"] if lo_side else o <= t["entry"]) if o else first
                if opened_past:   # 開盤就越過進場價：依規則不追，之後的停損／目標只當參考
                    self.sent.add(("entry", code))
                    self.sent.add(("gapskip", code))
                    og = f"開盤 {o:g}（{(o - y) / y * 100:+.1f}%）" if o else "開盤"
                    out.append(f"🚫 {label} {word}進場價到了 現價 {z:g}（{self._plan(t)}）"
                               f"（{og}已跳空越過進場價，依規則不追）")
                else:
                    self.sent.add(("wait", code))   # 價格到了，接著看技術確認（不對不進）
            if ("wait", code) in self.sent and ("entry", code) not in self.sent and not late:
                out += self._confirm_entry(q, t, st, label, word, lo_side, z, y, pct, now_ts)
            if ("entry", code) in self.sent:
                out += self._manage(t, st, label, lo_side, z, ("gapskip", code) in self.sent, code)
        if t.get("observe") and out:   # 候選先只觀察（做多 2026-12-25、做空 2026-12-29）：狀態照走、只記則數，進場／停損／目標都不推播
            self.observed[side] += len(out)
            out = []
        # 1b) 自訂到價提醒（config.live.price_alerts）
        for i, a in enumerate(self.lc["price_alerts"]):
            _k = ("pa", a.get("id") or i)
            if est or str(a.get("code")) != code or _k in self.sent:
                continue
            p = float(a["price"])
            triggered = (a.get("dir", "up") == "up" and z >= p) or (a.get("dir") == "down" and z <= p)
            if _k not in self.pa_seen:
                self.pa_seen.add(_k)
                if triggered:   # 開盤／啟用當下已越過：只建基準，不推（2026-12-24 降噪，只推盤中穿越）
                    self.sent.add(_k)
                    continue
            if triggered:
                self.sent.add(_k)
                if str(a.get("label") or "").startswith("P 樞紐"):
                    if now_ts - self.pivot_last.get(code, -1e9) < self.lc.get("pivot_cooldown_sec", 1800):
                        continue   # P 站上／跌破來回洗：30 分鐘內只推第一則
                    self.pivot_last[code] = now_ts
                _lab = (a.get("label") + " ") if a.get("label") else ""
                out.append(f"🔔 {label} 到價 {_lab}{'突破' if a.get('dir', 'up') == 'up' else '跌破'} {p:g}，現價 {z:g}")
        # 2) 漲跌幅跨階：只推最高階（預設 ±9%），3/5/7% 只標記不逐階推（2026-12-24 降噪）
        steps = sorted(self.lc.get("pct_steps") or [])
        for sign in ((1, -1) if not est and steps else ()):
            hit = [stp for stp in steps if sign * pct >= stp]
            fresh = [stp for stp in hit if ("pct", code, sign * stp) not in self.sent]
            for stp in hit:
                self.sent.add(("pct", code, sign * stp))
            if steps[-1] in fresh:
                out.append(f"{'📈' if sign > 0 else '📉'} {label} 漲跌幅 {pct:+.1f}% 現價 {z:g}")
        # 0) 當日均價線（VWAP）：用累計量的增量 × 當下成交價估算；第一次看到時用開盤價估前面的量
        if not est:
            if st.get("vv") is None:
                st["vv"], st["pv"] = q["v"], q["v"] * (q.get("o") or z)
            elif q["v"] > st["vv"]:
                st["pv"] += (q["v"] - st["vv"]) * z
                st["vv"] = q["v"]
        if st.get("vv") and code in self.quotes:   # 候選卡顯示均價線上/下（顯示觀察，不改通知規則）
            self.quotes[code]["vwap"] = round(st["pv"] / st["vv"], 2)
        # 3) 大額成交（用累計量的增量估算）；距上次觀察超過一個視窗（例如中間連線失敗）就只更新基準，
        #    不然好幾分鐘的累積量會被當成「一瞬間的大單」
        gap_ok = st["ts"] is not None and now_ts - st["ts"] <= self.lc["big_window_sec"]
        if not st["v"]:   # 當天第一筆成交量＝開盤集合競價（一次撮合），不是盤中大單：只當基準
            gap_ok = False
        if gap_ok and st["v"] is not None and q["v"] > st["v"]:
            dv = (q["v"] - st["v"]) * 1000 * z          # 張→股→金額
            st["win"].append((now_ts, dv, 0 if est else self._side(z, st)))
        st["v"], st["z"], st["ts"] = q["v"], z, now_ts
        st.update(best(q))
        w = st["win"]
        while w and now_ts - w[0][0] > self.lc["big_window_sec"]:
            w.popleft()
        tot = sum(x[1] for x in w)
        is_cand = t.get("side") in ("long", "short", "gap")   # 當沖即時監控=當日候選；追蹤股只走到價
        if is_cand and tot >= self.thr(code, "big") and now_ts - st["last_big"] >= self.lc["big_cooldown_sec"]:
            st["last_big"] = now_ts
            buy = sum(x[1] for x in w if x[2] > 0)
            sell = sum(x[1] for x in w if x[2] < 0)
            mid = tot - buy - sell
            lean = "外盤為主" if buy > sell * 1.3 + mid else "內盤為主" if sell > buy * 1.3 + mid else "內外盤均衡"
            if lean == "內盤為主":
                st["bigSellTs"] = now_ts
            rough = "，取樣少僅粗估" if len(w) < 3 else ""
            # 2026-12-23 降噪：big 只寫事件檔供網站顯示，不推 Discord
            self._event(now_ts, type="big", code=code, name=t["name"] or q["name"], val=round(tot), buy=round(buy), sell=round(sell),
                        lean=lean, z=z, pct=round(pct, 2))
            if nf.allow(nf.load_filter(), "big"):
                out.append(f"💰 {label} 大額成交 {tot/1e8:.2f} 億（{lean}{rough}）現價 {z:g}（{pct:+.1f}%）")
        # 開盤區間（ORB）：前 N 分鐘用當日高低記錄。開盤時 MIS 常回「-」（沒有成交價），
        # 只在有成交價時記錄會漏掉、區間變成一個價位，所以這裡不看 est
        if t.get("side") == "long" and q.get("h") and q.get("l") and 0 <= self._mins(now_ts) < self.lc["orb_min"]:
            st["orH"] = max(st.get("orH") or 0, q["h"])
            st["orL"] = min(st.get("orL") or q["l"], q["l"])
        # 5) 做多候選的盤中策略訊號
        if not est and t.get("side") == "long":
            out += self._strategies(q, t, st, label, z, y, pct, now_ts, tot)
        if not est and t.get("side") == "short":
            out += self._short_signals(q, t, st, label, z, pct, now_ts, tot, prev_z)
        # 4) 委買／委賣大單（最佳五檔裡單一價位的掛單金額）：同一檔同一邊合併成一則；
        #    冷卻期內只有出現比上次最大掛單大一倍以上的才再通知（避免同一批掛單每個價位各發一則）
        if not est and is_cand:
            walls = st.setdefault("walls", {})
            wthr = self.thr(code, "wall")
            for side, word in (("bid", "委買"), ("ask", "委賣")):
                big = [(price, size, size * 1000 * price) for price, size in (q.get("book") or {}).get(side, [])
                       if price and size and size * 1000 * price >= wthr]
                if not big:
                    continue
                last_ts, last_max = walls.get(side, (-1e9, 0))
                top = max(v for _, _, v in big)
                if now_ts - last_ts < self.lc["wall_cooldown_sec"] and top < last_max * 2:
                    continue
                walls[side] = (now_ts, top)
                big.sort(key=lambda x: x[0], reverse=(side == "bid"))   # 由最接近成交價的開始列
                lst = "、".join(f"{price:g}×{size:,.0f}張" for price, size, _ in big)
                tot = sum(v for _, _, v in big)
                # 2026-12-23 降噪：wall 只寫事件檔供網站顯示，不推 Discord
                for price, size, val in big:
                    self._event(now_ts, type="wall", code=code, name=t["name"] or q["name"], side=side, price=price,
                                size=size, val=round(val), z=z, pct=round(pct, 2))
                if nf.allow(nf.load_filter(), "wall"):
                    out.append(f"🧱 {label} {word}大單 {lst}（合計 {tot/1e8:.2f} 億）現價 {z:g}")
        return out


    @staticmethod
    def _checklist():
        return ("\n進場前30秒檢查 0/6：☐區間內不追價 ☐量能方向對 ☐停損先寫好到了就走 "
                "☐筆數未超、連虧2停手 ☐每檔只做第一筆 ☐出場模式先選好（還沒全過就先等）")

    @staticmethod
    def _plan(t):
        rr = t.get("rr")
        if rr is None and t.get("entry") and t.get("stop") and t.get("target"):
            d = abs(t["entry"] - t["stop"])
            rr = abs(t["target"] - t["entry"]) / d if d else None
        return (f"進場 {t['entry']:g}／停損 {t['stop']:g}／目標 {t['target']:g}"
                + (f"／rr {rr:.2f}" + ("⚠️<1.2不對不進" if rr < 1.2 else "") if rr else ""))

    def _confirm_entry(self, q, t, st, label, word, lo_side, z, y, pct, now_ts):
        """紀律進場（不對不進）：價格到進場價後，還要技術面確認才發「進場」：
        站上（做空：跌破）當日均價線、在開盤價之上（做空：之下）、離進場價不超過 chase_max_pct%（不追高）、不接近漲停。
        條件不符先發一次「不進」，之後條件轉好且價格還在追價範圍內才補發進場。"""
        code, lc = q["code"], self.lc
        vwap = st["pv"] / st["vv"] if st.get("vv") else None
        o = q.get("o")
        chase = (z / t["entry"] - 1) * 100 if lo_side else (t["entry"] / z - 1) * 100
        bad = []
        if lc.get("confirm_vwap", True) and vwap and (z < vwap if lo_side else z > vwap):
            bad.append(f"在均價線 {vwap:.2f} 之{'下' if lo_side else '上'}")
        if lc.get("confirm_open", True) and o and (z < o if lo_side else z > o):
            bad.append("黑K（低於開盤價）" if lo_side else "紅K（高於開盤價）")
        if chase > lc.get("chase_max_pct", 1.0):
            bad.append(f"已離進場價 {chase:.1f}%（不追）")
        if lo_side and z >= y * 1.1 * (1 - lc["limit_near_pct"] / 100):
            bad.append("接近漲停（不追）")
        if (z < t["entry"]) if lo_side else (z > t["entry"]):
            bad.append("跌回進場價之下" if lo_side else "彈回進場價之上")
        if bad:
            if ("nogo", code) not in self.sent:
                self.sent.add(("nogo", code))
                return [f"⏸️ {label} {word}進場價到了 現價 {z:g}（{self._plan(t)}），但{'、'.join(bad)}，條件不符不進（轉好會再通知）"]
            return []
        self.sent.add(("entry", code))
        st["best"], st["trail"] = z, None
        extra = "" if lo_side else self._short_warn(pct, now_ts, entry=True)
        return [(f"🎯 {label} {word}進場確認 現價 {z:g}（{self._plan(t)}；"
                 f"站{'上' if lo_side else '下'}均價線、{'紅' if lo_side else '黑'}K）{extra}{self._checklist()}")]

    def _manage(self, t, st, label, lo_side, z, ref, code):
        """紀律出場（該停要停、該走要走、放大獲利）：
        - 碰停損 → 停損出場
        - 走到進場→目標的 be_at（預設 70%，對齊結算口徑）→ 停損上移到進場價（保本）
        - 到目標 → 先出一半，剩下用移動停利：最高點回落 trail_frac ×（目標−進場）就出場，停利線只升不降
        開盤跳空沒進場的（ref）只發停損／到目標參考，不做移動停利。"""
        lc, out, sgn = self.lc, [], 1 if lo_side else -1
        word = "做多" if lo_side else "做空"
        note = "（開盤跳空未進場，僅參考）" if ref else ""
        if ("stop", code) in self.sent or ("trailx", code) in self.sent:
            return out
        e, sp, tp = t["entry"], t["stop"], t["target"]
        best = st["best"] = z if st.get("best") is None else (max(st["best"], z) if lo_side else min(st["best"], z))
        span = abs(tp - e)
        if ref:
            if sgn * (z - sp) <= 0:
                self.sent.add(("stop", code))
                out.append(f"🛑 {label} {word}觸及停損 現價 {z:g}（{self._plan(t)}）{note}")
            elif sgn * (z - tp) >= 0 and ("tgt", code) not in self.sent:
                self.sent.add(("tgt", code))
                out.append(f"✅ {label} {word}到達目標 現價 {z:g}（{self._plan(t)}）{note}")
            return out
        be = ("be", code) in self.sent
        if ("tgt", code) not in self.sent:
            cur = e if be else sp
            if sgn * (z - cur) <= 0:
                self.sent.add(("stop", code))
                out.append(f"🔒 {label} {word}回到成本 {e:g}，保本出場 現價 {z:g}" if be
                           else f"🛑 {label} {word}觸及停損 現價 {z:g}（{self._plan(t)}），立即出場")
                return out
            if not be and sgn * (best - e) >= lc.get("be_at", 0.7) * span:
                self.sent.add(("be", code))
                out.append(f"🔒 {label} {word}已走 {abs(best / e - 1) * 100:.1f}%（達目標距離70%），停損上移到進場價 {e:g}（保本）")
            if sgn * (z - tp) >= 0:
                self.sent.add(("tgt", code))
                st["trail"] = round(best - sgn * lc.get("trail_frac", 0.5) * span, 2)
                out.append(f"✅ {label} {word}到達目標 現價 {z:g}（{self._plan(t)}）：先出一半，其餘移動停利（{'跌破' if lo_side else '彈破'} {st['trail']:g} 出場）")
            return out
        new = round(best - sgn * lc.get("trail_frac", 0.5) * span, 2)   # 移動停利線只升不降
        old = st.get("trail")   # 重啟後沒有這個值（只記得到過目標）：最少也是剛到目標時的停利線
        if old is None:
            old = round(tp - sgn * lc.get("trail_frac", 0.5) * span, 2)
        st["trail"] = max(old, new) if lo_side else min(old, new)
        if sgn * (z - st["trail"]) <= 0:
            self.sent.add(("trailx", code))
            r = (z / e - 1) * 100 * sgn
            out.append(f"🏁 {label} {word}跌破移動停利 {st['trail']:g}，剩餘部位出場 現價 {z:g}（{r:+.2f}%，最高 {best:g}）"
                       if lo_side else
                       f"🏁 {label} {word}彈破移動停利 {st['trail']:g}，剩餘部位回補 現價 {z:g}（{r:+.2f}%，最低 {best:g}）")
        return out

    def _strategies(self, q, t, st, label, z, y, pct, now_ts, recent):
        lc, out = self.lc, []
        if self._mins(now_ts) >= lc["last_entry_min"]:
            return out
        now = datetime.fromtimestamp(now_ts, TZ)
        mins = (now.hour * 60 + now.minute) - (9 * 60)            # 開盤後幾分鐘
        vwap = st["pv"] / st["vv"] if st.get("vv") else None
        lim = y * 1.1
        near_lim = z >= lim * (1 - lc["limit_near_pct"] / 100)
        warn = "；⚠️ 接近漲停，不追" if near_lim else ""
        vw = f"，均價 {vwap:.2f}" if vwap else ""
        # 量增：近一個視窗的成交值 ÷ 開盤以來每個視窗的平均成交值
        per_win = (st["pv"] * 1000 / max(1.0, mins * 60 / lc["big_window_sec"])) if st.get("pv") and mins > 0 else None
        burst = recent / per_win if per_win else None
        vol_ok = burst is not None and burst >= lc["vol_burst"]
        code = q["code"]

        skipped = ("skip", code) in self.sent   # 開盤濾網已判今天不做：策略訊號照發但註明只供參考

        def sig(kind, text):
            self._event(now_ts, type="sig", side="long", sig=kind, code=code, name=t["name"] or q["name"], z=z, pct=round(pct, 2),
                        vwap=round(vwap, 2) if vwap else None, **({"skip": True} if skipped else {}))
            out.append(text + warn + ("（開盤不在濾網區間，今天不做，僅參考）" if skipped else ""))

        # 開盤量能
        if mins >= lc["open_vol_min"] and ("openvol", code) not in self.sent and t.get("avgVal") and st.get("pv"):
            self.sent.add(("openvol", code))
            val = st["pv"] * 1000
            if val >= t["avgVal"] * lc["open_vol_ratio"] and pct > 0:   # 量大但下跌不是做多訊號
                sig("量能", f"🔊 {label} 開盤 {mins} 分鐘成交 {val / 1e8:.2f} 億，已是近5日均量的 {val / t['avgVal'] * 100:.0f}%（量能明顯放大），現價 {z:g}（{pct:+.1f}%）")
        # ORB：開盤 N 分鐘內的區間在 feed() 記錄（含沒有成交價的報價）；之後突破區間高點且量增
        if mins < lc["orb_min"]:
            return out
        if st.get("orH") and ("orb", code) not in self.sent and z > st["orH"] and vol_ok:
            self.sent.add(("orb", code))
            far = (z / st["orH"] - 1) * 100
            late = f"；已離突破點 {far:.1f}%，不追" if far >= lc["orb_far_pct"] and not near_lim else ""
            sig("ORB", f"🟢 {label} ORB 突破開盤 {lc['orb_min']} 分鐘高點 {st['orH']:g}（區間 {st['orL']:g}～{st['orH']:g}），量增 {burst:.1f} 倍，現價 {z:g}（{pct:+.1f}%）{vw}{late}")
        if mins < int(lc["strat_start"][3:]) + (int(lc["strat_start"][:2]) - 9) * 60 or not vwap:
            return out
        # 均價線回測不破
        band, go = lc["vwap_band_pct"] / 100, lc["vwap_go_pct"] / 100
        if z > vwap * (1 + band):
            st["vwUp"] = True
        if st.get("vwUp") and vwap * (1 - band) <= z <= vwap * (1 + band):
            st["vwTouch"] = True
        if z < vwap * (1 - 3 * band):
            st["vwUp"] = st["vwTouch"] = False                     # 跌破均價線：重來
        if st.get("vwTouch") and z >= vwap * (1 + go) and now_ts - st.get("vwLast", -1e9) >= lc["vwap_cooldown_sec"]:
            st["vwTouch"], st["vwLast"] = False, now_ts
            sig("均價線", f"📐 {label} 回測均價線 {vwap:.2f} 不破、再轉強，現價 {z:g}（{pct:+.1f}%）")
        # N 字：先漲 → 回檔守均價線 → 放量過前高
        hi = q.get("h") or z
        if hi >= y * (1 + lc["n_rise_pct"] / 100):
            if z <= hi * (1 - lc["n_pull_pct"] / 100) and z >= vwap:
                if not st.get("nPull"):
                    st["nPull"], st["nHigh"], st["nLow"] = True, hi, z
                st["nLow"] = min(st["nLow"], z)
            elif z < vwap:
                st["nPull"] = False                                # 跌破均價線：支撐失守
        if st.get("nPull") and z > st["nHigh"] and vol_ok and ("n", code) not in self.sent:
            self.sent.add(("n", code))
            st["nPull"] = False
            sig("N字", f"⚡ {label} N字突破：前高 {st['nHigh']:g}（漲 {(st['nHigh'] / y - 1) * 100:.1f}%）回檔到 {st['nLow']:g} 守住均價線，再放量（{burst:.1f} 倍）過前高，現價 {z:g}（{pct:+.1f}%）")
        return out


    def _short_warn(self, pct, now_ts, entry=False):
        w, m = "", self.mkt()
        if entry and self._mins(now_ts) < self.lc["short_start_min"]:
            w += "（9:15 前先觀察，別急著空）"
        if pct >= self.lc["chase_pct"]:
            w += f"（⚠️ 漲幅已逾 {self.lc['chase_pct']:g}%，不追空）"
        if m["open_low"]:
            w += "（⚠️ 大盤開低，不追空）"
        return w

    def _short_signals(self, q, t, st, label, z, pct, now_ts, recent, prev_z):
        if self._mins(now_ts) >= self.lc["last_entry_min"]:
            return []
        lc, out, code = self.lc, [], q["code"]
        mins = self._mins(now_ts)
        # 急殺回補要一直記錄近 3 分鐘價格
        zs = st.setdefault("zs", deque())
        zs.append((now_ts, z))
        while zs and now_ts - zs[0][0] > lc["crash_sec"]:
            zs.popleft()
        if mins < lc["short_start_min"]:
            return out
        vwap = st["pv"] / st["vv"] if st.get("vv") else None
        burst = self._burst(st, now_ts, recent)
        warn = self._short_warn(pct, now_ts)
        below = vwap is not None and z < vwap
        vw = f"，均價 {vwap:.2f}" if vwap else ""

        def sig(kind, text, key=None, cool=None, add_warn=True):
            k = key or kind
            if now_ts - st.setdefault("sigTs", {}).get(k, -1e9) < (cool if cool is not None else lc["short_cooldown_sec"]):
                return
            st["sigTs"][k] = now_ts
            self._event(now_ts, type="sig", side="short", sig=kind, code=code, name=t["name"] or q["name"], z=z, pct=round(pct, 2),
                        vwap=round(vwap, 2) if vwap else None)
            out.append(text + (warn if add_warn else ""))

        # 爆量漲不動（買盤竭盡）
        if burst is not None and burst >= lc["short_burst"] and pct > -1 and prev_z is not None and z <= prev_z \
                and q.get("h") and z <= q["h"] * 0.995:
            sig("爆量不漲", f"🧯 {label} 爆量漲不動：量能 {burst:.1f} 倍但沒創高（高 {q['h']:g}），現價 {z:g}（{pct:+.1f}%）{vw}，可找空點")
        # 大單倒貨
        if st.get("bigSellTs") == now_ts and below:
            sig("大單倒貨", f"🔻 {label} 大單倒貨：近 {lc['big_window_sec']} 秒大額成交以內盤為主，價在均價線下，現價 {z:g}（{pct:+.1f}%）{vw}")
        # 五檔賣壓
        bk = q.get("book") or {}
        asks = sum(sz or 0 for _, sz in bk.get("ask", []))
        bids = sum(sz or 0 for _, sz in bk.get("bid", []))
        if len(bk.get("ask", [])) >= 3 and bids > 0 and asks / bids >= lc["ask_bid_ratio"] and below:
            sig("五檔賣壓", f"📉 {label} 五檔賣壓：委賣 {asks:,.0f} 張是委買 {bids:,.0f} 張的 {asks / bids:.1f} 倍，現價 {z:g}（{pct:+.1f}%）{vw}")
        if vwap:
            # 反彈均價線不過
            band, go = lc["vwap_band_pct"] / 100, lc["vwap_go_pct"] / 100
            if z < vwap * (1 - band):
                st["vdDown"] = True
            if st.get("vdDown") and vwap * (1 - band) <= z <= vwap * (1 + band):
                st["vdTouch"] = True
            if z > vwap * (1 + 3 * band):
                st["vdDown"] = st["vdTouch"] = False
            if st.get("vdTouch") and z <= vwap * (1 - go):
                st["vdTouch"] = False
                sig("反彈不過", f"📐 {label} 反彈到均價線 {vwap:.2f} 過不去、再轉弱，現價 {z:g}（{pct:+.1f}%）", cool=lc["vwap_cooldown_sec"])
            # 午盤：大盤開高走低時，弱勢股反彈後再轉弱
            pm = int(lc["pm_start"][:2]) * 60 + int(lc["pm_start"][3:]) - 9 * 60
            if mins >= pm and pct < 0 and below and self.mkt()["fade"]:
                st["pmLow"] = min(st.get("pmLow") or z, z)
                if z >= st["pmLow"] * (1 + lc["pm_bounce_pct"] / 100):
                    st["pmPeak"] = max(st.get("pmPeak") or z, z)
                if st.get("pmPeak") and z <= st["pmPeak"] * (1 - lc["pm_turn_pct"] / 100) and ("pm", code) not in self.sent:
                    self.sent.add(("pm", code))
                    sig("午盤空點", f"🎯 {label} 午盤大盤開高走低，弱勢股反彈到 {st['pmPeak']:g} 後再轉弱，現價 {z:g}（{pct:+.1f}%）{vw}")
        # 急殺回補（已經到做空進場價之後）
        if ("entry", code) in self.sent and zs:
            hi3 = max(x[1] for x in zs)
            if z <= hi3 * (1 - lc["crash_pct"] / 100):
                sig("急殺回補", f"⚡ {label} 急殺：{lc['crash_sec'] // 60} 分鐘內從 {hi3:g} 跌到 {z:g}（-{(1 - z / hi3) * 100:.1f}%），可考慮先回補",
                    key="crash", cool=600, add_warn=False)
        return out


_IPS = {}   # 主機 → 上次連上的位址


def dial(addr, timeout=None, source=None):
    """建立連線；DNS 查不到時改用上次連上的位址（12/29 盤中 134 次「查不到主機」，但這個網站的位址並沒有變）。憑證仍照主機名稱驗證。"""
    try:
        sock = socket.create_connection(addr, timeout, source)
    except socket.gaierror:
        if addr[0] not in _IPS:
            raise
        return socket.create_connection((_IPS[addr[0]], addr[1]), timeout, source)
    _IPS[addr[0]] = sock.getpeername()[0]
    return sock


class KeepAlive:
    """重用同一條連線的 GET（帶 cookie）。每個請求都重新查 DNS、握手一次，盤中很容易卡住；12/28 實測同一條連線每批約 0.2 秒，重新連線約 0.9 秒。"""
    IDLE = 18   # 閒置約 20～30 秒對方會自己關掉，超過就先換新的

    def __init__(self, jar=None):
        self.jar, self.conn, self.host, self.last = CookieJar() if jar is None else jar, None, None, 0.0
        self.stage = "connect"   # 失敗當下在做什麼：connect＝還沒連上，read＝連上了在等回應

    def close(self):
        if self.conn:
            self.conn.close()
        self.conn = None

    def _once(self, req, timeout):
        u = urllib.parse.urlsplit(req.full_url)
        if self.conn and (self.host != u.netloc or time.monotonic() - self.last > self.IDLE):
            self.close()
        self.stage = "connect"
        if self.conn is None:
            self.host = u.netloc
            self.conn = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(u.netloc, timeout=timeout)
            self.conn._create_connection = dial
            self.conn.connect()
        self.stage = "read"
        self.conn.sock.settimeout(timeout)
        self.jar.add_cookie_header(req)
        self.conn.request("GET", u.path + (f"?{u.query}" if u.query else ""), headers=dict(req.header_items()))
        r = self.conn.getresponse()
        body = r.read()
        self.jar.extract_cookies(r, req)
        self.last = time.monotonic()
        if r.will_close:
            self.close()
        return r, body

    def open(self, req, timeout=None, hops=3):
        reused = self.conn is not None
        try:
            try:
                r, body = self._once(req, timeout)
            except (ConnectionError, http.client.BadStatusLine):
                self.close()
                if not reused:
                    raise
                r, body = self._once(req, timeout)   # 舊連線剛好被對方關掉：換新連線補送一次
        except Exception:
            self.close()   # 逾時、讀到一半斷線的連線不能再用
            raise
        if r.status in (301, 302, 303, 307, 308) and r.getheader("Location") and hops:
            to = urllib.parse.urljoin(req.full_url, r.getheader("Location"))
            if urllib.parse.urlsplit(to).netloc == urllib.parse.urlsplit(req.full_url).netloc:
                return self.open(urllib.request.Request(to, headers=UA), timeout, hops - 1)
        if r.status >= 300:
            raise urllib.error.HTTPError(req.full_url, r.status, r.reason, r.headers, None)
        return io.BytesIO(body)


class Mis:
    HOME = ["https://mis.twse.com.tw/stock/index?lang=zhHant", "https://mis.twse.com.tw/stock/index.jsp"]
    API = ["https://mis.twse.com.tw/stock/api/getStockInfo.jsp"]

    RETRIES, RETRY_WAIT = 2, (1.5, 3.0)  # 暫時性錯誤（DNS 查不到、連線被斷、逾時、空白回應）隔 1.5／3 秒再試
    PARALLEL = 3  # 全市場掃描同時最多幾條連線：有的回應要好幾秒，一條一條等會拖慢其他批
    GAP = 2.0     # 兩次請求的開始至少隔幾秒（12/30 盤中實測隔 1.5 秒也沒有變差，留一點餘裕）

    def __init__(self, sleep=time.sleep):
        self.op = KeepAlive()
        self.ready, self.notes, self.sleep = False, [], sleep
        self.next, self.took, self.sent = 0.0, [], 0   # 下一次最早可以問的時間、成功請求各花幾秒、總請求數
        self.retry_ok, self.retry_kinds = 0, {}  # 靠重試救回的次數；各類暫時性錯誤出現次數
        self.lock, self.idle = threading.Lock(), queue.LifoQueue()   # 掃描專用的連線（主連線留給候選股輪詢，兩邊會同時用），優先重用剛用過的
        for _ in range(self.PARALLEL):
            self.idle.put(KeepAlive(self.op.jar))

    @staticmethod
    def transient(ex):
        """暫時性錯誤才重試；HTTP 錯誤碼（已轉 RuntimeError）不重試。空白或不完整的回應（JSON 解不開）算暫時性：12/28 估計有兩百多批因此直接放棄。"""
        if isinstance(ex, urllib.error.HTTPError):
            return False
        return isinstance(ex, (OSError, http.client.HTTPException, ValueError))   # URLError、TimeoutError、ConnectionError 都是 OSError

    @staticmethod
    def kind(ex):
        if isinstance(ex, ValueError):
            return "empty"
        r = repr(getattr(ex, "reason", ex))
        return ("dns" if "gaierror" in r or "Name or service" in r or "No address" in r
                else "timeout" if "timed out" in r.lower() or "Timeout" in r
                else "reset" if "Reset" in r or "Refused" in r or "Aborted" in r else "other")

    # 15 秒（12/24）逾時 345 次、6 秒（12/28）逾時 1557 次，抓到的反而更少：盤中有些回應慢但會來，切太短等於白等再重問一次
    TIMEOUT = 10

    def _get(self, url, timeout=None, op=None):
        req = urllib.request.Request(url, headers=UA)
        try:
            with (op or self.op).open(req, timeout=timeout or self.TIMEOUT) as r:
                return r.read()
        except urllib.error.HTTPError as ex:  # 讓錯誤訊息帶上網址，除錯才知道哪一個網址壞了
            err = RuntimeError(f"HTTP {ex.code} {url.split('?')[0]}")
            err.code = ex.code
            raise err from None

    def _warm(self, op=None):
        """先開首頁拿 cookie；首頁網址改過也沒關係，失敗只記錄，不中斷。"""
        for u in self.HOME:
            try:
                self._get(u, op=op)
                self.notes.append(f"cookie OK: {u}")
                break
            except Exception as ex:  # noqa: BLE001
                self.notes.append(f"cookie 失敗: {redact(ex)[:120]}")

    def fetch_once(self, exch):
        """只問一次、不原地重試（全市場掃描用：失敗的那批排到最後再補）。可以同時從 PARALLEL 個執行緒呼叫，各用一條連線。"""
        op = self.idle.get()
        try:
            return self.fetch(exch, 0, op)
        finally:
            self.idle.put(op)

    def fetch(self, exch, retries=None, op=None):
        with self.lock:   # 排隊：跟上一次請求的開始至少隔 GAP 秒
            now = time.monotonic()
            at = max(now, self.next)
            self.next = at + self.GAP
        if at > now:
            self.sleep(at - now)
        return self._fetch(exch, self.RETRIES if retries is None else retries, op or self.op)

    def _fetch(self, exch, retries, op):
        with self.lock:   # 同時掃描時只要一條連線去拿 cookie（大家共用）
            cold, self.ready = not self.ready, True
        if cold:
            self._warm(op)
        q = "?ex_ch=" + urllib.parse.quote("|".join(exch), safe="|_.") + f"&json=1&delay=0&_={int(time.time() * 1000)}"
        last = None
        for base in self.API:
            for i in range(retries + 1):
                t = time.monotonic()
                with self.lock:
                    self.sent += 1
                try:
                    raw = self._get(base + q, op=op)
                    arr = json.loads(raw.decode("utf-8", "replace")).get("msgArray", [])
                    self.took.append(time.monotonic() - t)
                    if i:
                        self.retry_ok += 1
                    return raw, arr
                except Exception as ex:  # noqa: BLE001
                    last = ex
                    if not self.transient(ex):
                        break
                    k = self.kind(ex)
                    if k == "timeout" and getattr(op, "stage", None) == "connect":
                        k = "timeout_connect"   # 連都連不上，和連上了但回應太慢分開記
                    with self.lock:
                        self.retry_kinds[k] = self.retry_kinds.get(k, 0) + 1
                    if i < retries:
                        self.sleep(self.RETRY_WAIT[min(i, len(self.RETRY_WAIT) - 1)])
        raise last

    def summary(self):
        """請求次數與回應時間，寫進偵錯報告。"""
        g = sorted(self.took)
        out = {"請求數": self.sent, "成功": len(g), "失敗原因": dict(self.retry_kinds)}
        if g:
            out.update({"回應中位數秒": round(g[len(g) // 2], 2), "回應九成內秒": round(g[int(len(g) * 0.9)], 2), "回應最長秒": round(g[-1], 2)})
        return out


ALERTS_URL = "https://haocorner.github.io/gongbei/data/alerts.json"


def fetch_alerts():
    """到價提醒清單：先讀追蹤同步 Worker（env WATCHLIST_URL），失敗 fallback 網站 data/alerts.json。"""
    for url in [u for u in [os.environ.get("WATCHLIST_URL"), ALERTS_URL] if u]:
        got = _fetch_alerts_url(url)
        if got is not None:
            return got
    return None


def _fetch_alerts_url(url):
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=10) as r:
            d = json.loads(r.read().decode("utf-8", "replace"))
        out = []
        for a in d.get("alerts") or []:
            if a.get("code") and a.get("kind") == "levels":
                out.append({"id": str(a.get("id") or f"{a['code']}-levels"), "code": str(a["code"]),
                            "kind": "levels", "name": a.get("name", "")})
            elif a.get("code") and a.get("price"):
                out.append({"id": str(a.get("id") or f"{a['code']}-{a['price']}-{a.get('dir', 'up')}"),
                            "code": str(a["code"]), "price": float(a["price"]),
                            "dir": a.get("dir", "up"), "name": a.get("name", "")})
        return out
    except Exception:  # noqa: BLE001
        return None


def levels_for(stock, cfg):
    """隔日關鍵價位（樞紐 R2/R1/P/S1/S2）＋做多進場條件（進場/停損/目標），與網站個股頁同公式。"""
    from .screen import tick, round_down
    h, l, c = stock.get("h") or [], stock.get("l") or [], stock.get("c") or []
    if len(c) < 6:
        return []
    hi, lo, cl = h[-1], l[-1], c[-1]
    P = (hi + lo + cl) / 3
    R1, S1 = 2 * P - lo, 2 * P - hi
    R2, S2 = P + (hi - lo), P - (hi - lo)
    amps = [(h[i] - l[i]) / c[i - 1] * 100 for i in range(max(1, len(c) - 5), len(c)) if c[i - 1]]
    amp5 = sum(amps) / len(amps) if amps else None
    p = cfg.get("price", {})
    entry = round(hi + tick(hi), 2)
    if p.get("stop_amp") and amp5:
        stop = round_down(entry * (1 - p["stop_amp"] * amp5 / 100))
        target = round_down(min(entry * (1 + p["target_amp"] * amp5 / 100), cl * 1.1))
    else:
        low_stop = round_down(lo - tick(lo))
        lo_b, hi_b = p.get("low_stop_band", [0.97, 0.98])
        stop = low_stop if entry * lo_b <= low_stop <= entry * hi_b else round_down(entry * (1 - p.get("stop_pct", 0.02)))
        swing = max(h[-6:])
        target = round_down(min(max(swing, entry * (1 + p.get("target_min_pct", 0.03))), entry * (1 + p.get("target_max_pct", 0.05))))
    lv = [("進場價", entry, "up"), ("目標價", target, "up"), ("停損價", stop, "down"),
          ("R1 第一壓力", round(R1, 2), "up"), ("R2 第二壓力", round(R2, 2), "up"),
          ("S1 第一支撐", round(S1, 2), "down"), ("S2 第二支撐", round(S2, 2), "down"),
          ("P 樞紐（站上）", round(P, 2), "up"), ("P 樞紐（跌破）", round(P, 2), "down")]
    return [{"label": n, "price": v, "dir": d} for n, v, d in lv if v and v > 0]


def expand_alert(a, stocks, cfg):
    """到價提醒的一筆 → 要盯的價位；關鍵價位（kind=levels）展開成多筆，parent 記原本的 id。"""
    if a.get("kind") != "levels":
        return [a]
    return [{"id": f"{a['id']}-{lv['label']}", "parent": a["id"], "code": a["code"], "name": a.get("name", ""), **lv}
            for lv in levels_for(stocks.get(a["code"]) or {}, cfg)]


def read_picks(picks_path="docs/picks.json"):
    try:
        with open(picks_path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def observe_note(cfg):
    who = "、".join(w for w, on in (("做多", long_observe(cfg)), ("做空", short_observe(cfg))) if on)
    return f"{who}候選先只觀察，不發進場提醒。" if who else ""


def load_targets(cfg, picks_path="docs/picks.json", d=None):
    lc = live_cfg(cfg)
    T = {}
    if d is None:
        d = read_picks(picks_path)
    from .screen import short_cfg
    obs = {"long": long_observe(cfg), "short": short_observe(cfg)}
    sides = (("long", "picks"), ("short", "shorts")) if short_cfg(cfg)["enabled"] else (("long", "picks"),)   # 舊做空候選停用就不監控
    for side, key in sides:
        for p in d.get(key, []):
            T[p["symbol"]] = {"name": p["name"], "side": side, "entry": p["entryPrice"], "stop": p["stopPrice"],
                              "target": p["targetPrice"], "ex": "tse" if p["market"] == "TWSE" else "otc",
                              "openMin": p.get("openMin"), "openMax": p.get("openMax"), "rr": p.get("riskReward"),
                              "avgVol5": p.get("avgVol5"), "observe": obs[side]}
    for code in list(lc["watch"]) + [a.get("code") for a in lc["price_alerts"]]:
        T.setdefault(str(code), {"name": "", "side": None, "ex": None})
    return T


def attach_avg(T, days=5):
    """每檔近 N 日平均成交值（元），用來調整大單門檻。讀 data/snapshots，失敗就不調整。"""
    try:
        from . import store
        snaps = [store.load(d) for d in store.dates()[-days:]]
    except Exception:  # noqa: BLE001
        return
    for code, t in T.items():
        vals = [s["quotes"][code]["value"] for s in snaps if s and code in s.get("quotes", {}) and s["quotes"][code].get("value")]
        if vals:
            t["avgVal"] = sum(vals) / len(vals)


EVENTS_PATH = os.path.join("docs", "data", "live_events.json")
SENT_PATH = os.path.join("data", "sent_state.json")


def save_sent(mon, day):
    """去重狀態落檔：監控重啟讀回，不重推一波到價/進場（2026-12-23 推播 bug 修復）。"""
    try:
        os.makedirs(os.path.dirname(SENT_PATH), exist_ok=True)
        with open(SENT_PATH, "w", encoding="utf-8") as f:
            json.dump({"date": day, "sent": sorted((list(k) for k in mon.sent), key=str)}, f, ensure_ascii=False)
    except OSError:
        pass


def load_day(mon, day):
    """同一天重啟：讀回已發過的通知，以及當天的訊號紀錄、封板追蹤、開盤前報告，不然重啟後會被空的蓋掉（2026-12-25）。"""
    n = load_sent(mon, day)
    try:
        with open(EVENTS_PATH, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return n
    if doc.get("date") != day:
        return n
    mon.events = list(doc.get("events") or [])
    _load_seal(mon, doc)
    mon.preopen = doc.get("preopen")
    mon.dc_status = doc.get("dcStatus")
    for e in mon.events:   # 全市場訊號的「每檔每天次數／冷卻」也接回來，避免重啟後同一檔重發
        u, code = None, e.get("code")
        if code and e.get("type") in ("pick", "flow", "streak"):
            u = mon.ustate.setdefault(code, {})
        if u is None:
            continue
        try:
            ts = datetime.strptime(f"{day} {e['t'][:5]}", "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp()
        except (KeyError, ValueError):
            ts = -1e9
        if e["type"] == "pick":
            u["picked"] = True
        elif e["type"] == "flow":
            u["last"], u["n"] = ts, u.get("n", 0) + 1
        else:
            u["stk_last"], u["stk_cnt"] = ts, u.get("stk_cnt", 0) + 1
    return n


def gap_text(day, now, opening, min_sec=120):
    """盤中重啟：從上一次還在跑的時間算起，停了 min_sec 秒以上就回傳要推的說明，不然 None。要在寫入新的即時檔之前呼叫。"""
    try:
        with open(EVENTS_PATH, encoding="utf-8") as f:
            doc = json.load(f)
        last = datetime.strptime(f"{day} {doc['index']['ts']}", "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ) if doc.get("date") == day else None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if last is None or now <= opening:
        return None
    last = max(last, opening)                         # 開盤前就停的，從開盤算起
    sec = (now - last).total_seconds()
    if sec < min_sec:
        return None
    return (f"⚠️ 即時監控：{last:%H:%M}～{now:%H:%M} 中斷約 {round(sec / 60)} 分鐘，已自動接回。\n"
            "這段時間的大單、選股、連買連賣訊號沒有掃到，不會補發；停損和到價如果現在仍然成立，會照樣通知。")


def beat():
    """告訴看門程式（live_guard.py）監控還在動。"""
    if os.environ.get("LIVE_ALIVE"):
        try:
            with open(os.environ["LIVE_ALIVE"], "w") as f:
                f.write(str(time.time()))
        except OSError:
            pass


def _load_seal(mon, doc):
    """封板追蹤讀回：重啟時當作仍封著，下次看到打開再封回才加一次開板。"""
    mon.seal = {c: {"sealTime": v.get("sealTime"), "openCnt": v.get("openCnt") or 0, "sealed": True}
                for c, v in (doc.get("seal") or {}).items() if isinstance(v, dict)}


def load_sent(mon, day):
    # 優先讀 live_events.json（workflow 每 2 分鐘提交，跨 run 持久）；sent_state.json 為本機備援
    for path in (EVENTS_PATH, SENT_PATH):
        try:
            with open(path, encoding="utf-8") as f:
                doc = json.load(f)
            if doc.get("date") == day:
                mon.sent |= {tuple(k) for k in doc.get("sent") or [] if isinstance(k, list)}
        except (OSError, ValueError):
            pass
    return len(mon.sent)


def night_should_alert(pct, alerted):
    """夜盤異常：|pct|≥0.8 且比同方向上次推播再擴大 ≥0.8（2026-12-24 由 0.4 放寬減推）；反方向獨立判斷不被壓。"""
    return abs(pct) >= 0.8 and abs(pct) >= float((alerted or {}).get("pos" if pct > 0 else "neg") or 0) + (0.8 if (alerted or {}).get("pos" if pct > 0 else "neg") else 0)


def write_events(mon, day, ts=None):
    if getattr(mon, "sent", None):
        save_sent(mon, day)
    try:
        os.makedirs(os.path.dirname(EVENTS_PATH), exist_ok=True)
        with open(EVENTS_PATH, "w", encoding="utf-8") as f:
            doc = {"date": day, "events": mon.events, "quotes": mon.quotes, "index": mon.index_block(ts or time.time()),
                   "sent": sorted((list(k) for k in getattr(mon, "sent", [])), key=str)}
            if getattr(mon, "night_alerted", None):
                doc["nightAlerted"] = mon.night_alerted
            if getattr(mon, "hedge", None):
                doc["hedge"] = mon.hedge   # 夜盤避險提示（網站隔日沖卡片顯示）
            if getattr(mon, "seal", None):
                doc["seal"] = {c: {"sealTime": v["sealTime"], "openCnt": v["openCnt"]}
                               for c, v in mon.seal.items() if v.get("sealTime")}
            if getattr(mon, "dc_status", None):
                doc["dcStatus"] = mon.dc_status   # Discord 狀態訊息的編號：重啟後接著改同一則
            if getattr(mon, "preopen", None):
                doc["preopen"] = mon.preopen   # 開盤前報告（網站今日盤勢顯示）
            json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    except OSError:
        pass


MIN_DIR = os.path.join("data", "minutes")


def save_minutes(mon, day, run=None, keep=120):
    """監控名單的 1 分 K 存 data/minutes/D.json.gz（{代號: [[HHMM, 開, 高, 低, 收, 累計量], ...]}），保留 keep 天。"""
    import gzip
    bars = {c: [[hm] + v for hm, v in sorted(st["bars"].items())] for c, st in mon.state.items() if st.get("bars")}
    for c, u in mon.ustate.items():   # 全市場：[HHMM, 收, 累計量]
        if u.get("bars") and c not in bars:
            bars[c] = [[hm, v[0], v[1]] for hm, v in sorted(u["bars"].items())]
    if not bars:
        return None
    try:
        os.makedirs(MIN_DIR, exist_ok=True)
        path = os.path.join(MIN_DIR, f"{day}.json.gz")
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(bars, f, separators=(",", ":"))
        for old in sorted(x for x in os.listdir(MIN_DIR) if x.endswith(".json.gz"))[:-keep]:
            os.remove(os.path.join(MIN_DIR, old))
        if run:
            run.note(f"1 分 K 已存：{len(bars)} 檔")
        return path
    except OSError as ex:
        if run:
            run.note(f"1 分 K 存檔失敗：{ex!r}"[:200])
        return None


def load_profiles(today, days=5, win=5, min_bars=150):
    """同時段量能基準：最近 days 個交易日的 1 分 K（data/minutes），每檔每分鐘「前 win 分鐘成交量（張）」的平均。
    回傳 {代號: [第 0～270 分鐘的平均量（張）或 None]}。盤中量呈 U 型（開盤、收盤大，中午小），比全天平均準。
    分鐘數不足 min_bars 的日子（例如收盤後才啟動的監控）不採用。"""
    import gzip
    if not os.path.isdir(MIN_DIR):
        return {}
    files = sorted(f for f in os.listdir(MIN_DIR) if f.endswith(".json.gz") and f[:10] < today)[-days:]
    acc = {}
    for f in files:
        try:
            with gzip.open(os.path.join(MIN_DIR, f), "rt", encoding="utf-8") as fh:
                bars = json.load(fh)
        except (OSError, ValueError):
            continue
        for code, rows in bars.items():
            if len(rows) < min_bars:
                continue
            cum, last, j = [0.0] * 271, 0.0, 0
            pts = sorted((int(r[0][:2]) * 60 + int(r[0][2:]) - 540, r[-1]) for r in rows if r and r[-1] is not None)
            for m in range(271):
                while j < len(pts) and pts[j][0] <= m:
                    last = max(last, float(pts[j][1])); j += 1
                cum[m] = last
            a = acc.setdefault(code, [[0.0, 0] for _ in range(271)])
            for m in range(win, 271):
                a[m][0] += cum[m] - cum[m - win]; a[m][1] += 1
    return {c: [(x[0] / x[1] if x[1] >= 2 and x[0] > 0 else None) for x in a] for c, a in acc.items()}


FLOW_DIR = os.path.join("data", "flow")


def save_flow(mon, day, summary, pick_summary=None, sig_summary=None):
    """大單打入／盤中選股訊號與到收盤的結果存 data/flow/D.json（累積後用來評估訊號好不好）。"""
    try:
        os.makedirs(FLOW_DIR, exist_ok=True)
        with open(os.path.join(FLOW_DIR, f"{day}.json"), "w", encoding="utf-8") as f:
            json.dump({"date": day, "summary": summary, "pickSummary": pick_summary,
                       "sigSummary": sig_summary,
                       "events": [e for e in mon.events if e.get("type") in ("flow", "pick", "streak", "ob_ratio", "sig", "open_rvol")],
                       # 隔日沖績效要知道當時買不買得到（overnight.buyable，2026-12-25）
                       "onEntry": [{k: e.get(k) for k in ("code", "side", "t", "z", "book")} for e in mon.events if e.get("type") == "on_entry"]},
                      f, ensure_ascii=False, separators=(",", ":"))
    except OSError:
        pass


def _taifex_post(path, body, cfg):
    req = urllib.request.Request(f"https://mis.taifex.com.tw/futures/api/{path}",
                                 data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=cfg.get("timeout", 30)) as r:
        obj = json.loads(r.read().decode("utf-8"))
    return obj.get("RtData") or {} if str(obj.get("RtCode")) == "0" else None


def fetch_fut_quote(cfg, sess="day"):
    """台指期近月即時報價（期交所 MIS API；sess=day 日盤／night 夜盤）。失敗回 None（下輪再試，不擋監控）。"""
    mt, suf = ("0", "-F") if sess == "day" else ("1", "-M")
    body = {"MarketType": mt, "SymbolType": "F", "KindID": "1", "CID": "TXF", "ExpireMonth": "",
            "RowSize": "全部", "PageNo": "", "SortColumn": "", "AscDesc": "A"}
    try:
        data = _taifex_post("getQuoteList", body, cfg)
        if data is None:
            return None
        near = next((x for x in data.get("QuoteList") or []
                     if re.fullmatch(r"TXF[A-Z]\d" + suf, x.get("SymbolID", ""))), None)
        if not near:
            return None
        return {"name": near.get("DispCName"), "sym": near.get("SymbolID"), "sess": sess,
                "last": num(near.get("CLastPrice")), "ref": num(near.get("CRefPrice")),
                "diff": num(near.get("CDiff")), "rate": num(near.get("CDiffRate")), "time": near.get("CTime"),
                "date": near.get("CDate"), "vol": int(num(near.get("CTotalVolume")) or 0)}
    except Exception:  # noqa: BLE001 即時報價失敗不擋監控
        return None


def seed_fut_ticks(cfg, sess="night"):
    """抓期交所現成的 1 分 K 當底（夜盤監控分段啟動時接續整晚走勢）。回 (ticks, 累計量)。"""
    q = fetch_fut_quote(cfg, sess)
    if not q or not q.get("sym"):
        return [], 0
    try:
        d = _taifex_post("getChartData1M", {"SymbolID": q["sym"]}, cfg) or {}
        from .sources import norm_ticks
        ticks = norm_ticks(d.get("Ticks"))
        return ticks, q.get("vol") or 0
    except Exception:  # noqa: BLE001
        return [], 0


def _finish_run(run):
    run.write()
    print(f"\n=== {run.name}: {run.summary()} ===")
    return 1 if run.failed_critical() else 0


def refresh_close_index(mon, day, mis=None):
    """指數正式收盤約 13:33 才出（13:30 那筆還不是收盤）：夜盤啟動時向 MIS 再抓一次同一天的加權／櫃買指數蓋掉。"""
    try:
        _raw, arr = (mis or Mis()).fetch(["tse_t00.tw", "otc_o00.tw"])
    except Exception:  # noqa: BLE001
        return None
    out = []
    for m in arr or []:
        d = str(m.get("d") or "")
        if len(d) != 8 or f"{d[:4]}-{d[4:6]}-{d[6:]}" != day:
            continue
        q = parse_msg(m)
        if not q.get("z"):
            continue
        if m.get("c") == "t00":
            mon.index = q
        elif m.get("c") == "o00":
            mon.otc = q
        else:
            continue
        out.append(f"{m.get('c')} {q['z']}（{q.get('t', '')}）")
    return "、".join(out) or None


def run_futnight(cfg, args, sleep=time.sleep, now_fn=lambda: datetime.now(TZ), mis=None):
    """夜盤即時監控：15:00～05:00 每 30 秒抓台指期夜盤，寫即時檔供網站更新；美股開盤後推一次隔日沖夜盤避險提示。"""
    run = Run("futnight")
    now = now_fn()
    # GitHub 單一 job 最長 6 小時，超過會被強制取消（顯示 cancelled、最後的提交也不會跑）：自己在 5 小時 45 分收尾，下一段接力
    hard_stop = now + timedelta(minutes=(cfg.get("live") or {}).get("night_max_min", 345))
    base = (now - timedelta(hours=5)).date()   # 凌晨那段算前一天的夜盤
    if base.weekday() >= 5 or base.isoformat() in cfg.get("skip_dates", []):
        run.note(f"{base.isoformat()} 休市、沒有夜盤，不啟動")
        return _finish_run(run)
    end = night_end(now)
    if end is None:
        # 提早啟動（排程設在開盤前 5 分鐘）：等到下一個夜盤起點再開始，開盤即更新
        for hh in (15, 21, 3):
            nxt = now.replace(hour=hh, minute=0, second=0, microsecond=0)
            if now < nxt <= now + timedelta(minutes=35):
                run.note(f"提早啟動，等到 {hh:02d}:00 夜盤開盤")
                sleep(max(1.0, (nxt - now_fn()).total_seconds()))
                now = now_fn()
                end = night_end(now)
                break
    if end is None:
        run.note("不在夜盤時段（15:00～05:00），不啟動")
        return _finish_run(run)
    mon = Monitor({}, live_cfg(cfg))
    keep_day = _keep_day_session(mon, now)
    if keep_day:
        run.note(f"保留 {keep_day} 日盤的大單訊號、個股收盤價與指數（夜盤只更新台指期）")
        fixed = refresh_close_index(mon, keep_day, mis)
        if fixed:
            run.note(f"指數改用正式收盤：{fixed}")
    ticks, vol = seed_fut_ticks(cfg, "night")
    if ticks:
        mon.fut_ticks, mon._fut_vol = ticks, vol
        run.note(f"已接續夜盤分K {len(ticks)} 根")
    stats = {"polls": 0, "fail": 0, "sent": 0, "dc_skipped": 0, "dc_fail": 0}
    night_ref = None   # 夜盤只推異常：±0.8% 起推、每再擴大 0.4% 再推；正負方向獨立（反向不被壓），狀態落 live_events 重啟不重推
    mon.night_alerted = {"pos": 0.0, "neg": 0.0}
    try:
        with open(EVENTS_PATH, encoding="utf-8") as _f:
            _prev = json.load(_f)
        if isinstance(_prev.get("nightAlerted"), dict):
            mon.night_alerted.update({k: float(v) for k, v in _prev["nightAlerted"].items() if k in ("pos", "neg")})
    except (OSError, ValueError, TypeError):
        pass
    day = now.strftime("%Y-%m-%d")
    hedge_at, hedge_doc = _hedge_setup(cfg, now, keep_day, mon)
    if hedge_at:
        run.note(f"夜盤避險提示預定 {hedge_at.strftime('%H:%M')}（美股開盤後 10 分鐘）")
    if hard_stop < end:
        run.note(f"本段最多跑到 {hard_stop.strftime('%H:%M')}（之後由下一段接力）")
        end = hard_stop
    while now_fn() < end:
        t0 = now_fn()
        q = fetch_fut_quote(cfg, "night")
        if q:
            stats["polls"] += 1
            mon.feed_fut(q, t0.timestamp())
            if q.get("last"):
                night_ref = night_ref or q.get("ref") or q["last"]
                _pct = (q["last"] / night_ref - 1) * 100
                if night_should_alert(_pct, mon.night_alerted):
                    mon.night_alerted["pos" if _pct > 0 else "neg"] = abs(_pct)
                    dc_send(f"🌙 夜盤異常波動：台指期 {q['last']:,.0f}（{_pct:+.2f}%）", stats, category="report")
            if q.get("date") and len(q["date"]) == 8 and not keep_day:
                day = f"{q['date'][:4]}-{q['date'][4:6]}-{q['date'][6:]}"
            if hedge_at and t0 >= hedge_at:
                hedge_at = None   # 每晚一次
                _hedge_send(cfg, hedge_doc, q, mon, stats, run, t0)
            write_events(mon, keep_day or day, t0.timestamp())
        else:
            stats["fail"] += 1
        sleep(max(1.0, 30 - (now_fn() - t0).total_seconds()))
    write_events(mon, keep_day or day, now_fn().timestamp())
    run.note(f"夜盤監控結束：成功 {stats['polls']} 次、失敗 {stats['fail']} 次、分K {len(mon.fut_ticks)} 根")
    return _finish_run(run)


def prev_overnight(today):
    """上一個交易日的隔日沖名單（今天要出場的部位）；沒有就回 None。"""
    from . import overnight
    try:
        days = sorted(f[:10] for f in os.listdir(overnight.DIR) if f.endswith(".json") and f[:10] < today)
        with open(os.path.join(overnight.DIR, days[-1] + ".json"), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError, IndexError):
        return None
    return doc if doc.get("rows") else None


def overnight_exit_text(doc, quotes, kind="ro", top=10):
    """隔日沖出場通知。kind=ro：開盤出場（強勢漲停、放空類），用開盤價對昨收；rc：收盤出場（急跌翻紅），用現價。"""
    rows = [r for r in doc.get("rows", []) if r.get("exit", "ro") == kind]
    if not rows:
        return None
    out = []
    for r in rows[:top]:
        q = quotes.get(r["c"]) or {}
        px = q.get("o") if kind == "ro" else q.get("p")
        cl, short = r.get("close"), r.get("side") == "short"
        if px and cl:
            ret = (cl / px - 1) * 100 if short else (px / cl - 1) * 100
            out.append(f"{'回補' if short else '賣出'} {r['c']} {r['n']} 昨收 {cl:g} → {'開' if kind == 'ro' else '現'} {px:g}（{ret:+.2f}%）")
        else:
            out.append(f"{'回補' if short else '賣出'} {r['c']} {r['n']} 昨收 {cl:g}（沒抓到報價，請看盤）")
    head = (f"🌙 隔日沖出場（{doc['date'][5:].replace('-', '/')} 名單）：開盤出場" if kind == "ro"
            else f"⏰ 隔日沖出場（{doc['date'][5:].replace('-', '/')} 急跌翻紅）：13:25～13:30 收盤出場")
    return head + "\n" + "\n".join(out) + (f"\n…另 {len(rows) - top} 檔見網站" if len(rows) > top else "")


def daytrade_exit_text(mon):
    """13:20 當沖出場提醒：已確認進場、還沒停損／保本／移動停利出場（開盤跳空不追的不算）的部位；到目標出一半的剩餘部位也算。"""
    rows = []
    for code, t in mon.T.items():
        if t.get("side") not in ("long", "short") or t.get("observe") or ("entry", code) not in mon.sent:
            continue
        if any((k, code) in mon.sent for k in ("gapskip", "stop", "trailx")):
            continue   # 到目標已出一半的，剩下一半收盤前也要出
        z = (mon.state.get(code) or {}).get("z") or (mon.quotes.get(code) or {}).get("p")
        e, lo = t["entry"], t["side"] == "long"
        r = ((z / e - 1) * 100 if lo else (e / z - 1) * 100) if z else None
        rows.append(f"{'買' if lo else '空'} {code} {t['name']} 進 {e:g} → 現 {z if z else '—'}" + (f"（{r:+.2f}%）" if r is not None else "")
                    + ("（剩半）" if ("tgt", code) in mon.sent else ""))
    if not rows:
        return None
    return "⏰ 當沖部位出場：13:25～13:30 收盤集合競價" + ("賣出／回補" if any(r.startswith("空") for r in rows) else "賣出") + "\n" + "\n".join(rows)


def _hedge_setup(cfg, now, keep_day, mon):
    """夜盤避險提示：當晚要不要發、幾點發。回傳 (時間, 隔日沖名單)；不用發回 (None, None)。
    時間＝美股開盤（紐約 09:30）後 10 分鐘換成台北時間（冬令約 22:40、夏令約 21:40），3 小時內有效。"""
    from zoneinfo import ZoneInfo
    from . import overnight
    oc = cfg.get("overnight") or {}
    if not oc.get("hedge", True):
        return None, None
    d = keep_day or (now - timedelta(hours=5)).date().isoformat()
    try:
        with open(os.path.join(overnight.DIR, f"{d}.json"), encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return None, None
    if not doc.get("rows") or (getattr(mon, "hedge", None) or {}).get("date") == d:
        return None, None   # 名單空白、或這晚已經發過（下一段接力時不重發）
    base = (now - timedelta(hours=5)).date()
    ny = datetime(base.year, base.month, base.day, 9, 40, tzinfo=ZoneInfo("America/New_York")).astimezone(TZ)
    if ny.date() < base or ny < now - timedelta(hours=3):
        return None, None
    return ny, doc


def _hedge_send(cfg, doc, q, mon, stats, run, t0):
    from . import overnight
    try:
        live = overnight.fetch_us_live(cfg)
        plan = overnight.hedge_plan(doc, q, live, capital=(cfg.get("overnight") or {}).get("capital", 1_000_000))
    except Exception as ex:  # noqa: BLE001
        run.note(f"夜盤避險提示失敗：{ex!r}"[:200])
        return
    if not plan:
        return
    mon.hedge = {"date": doc["date"], "at": t0.strftime("%H:%M"), "need": plan["need"], "side": plan["side"],
                 "lots": plan["lots"], "text": plan["text"]}
    sent = dc_send(plan["text"], stats, category="overnight")
    run.note(f"夜盤避險提示（{'已推播' if sent else '未推播'}）：" + plan["text"].replace("\n", "｜")[:300])


def _keep_day_session(mon, now):
    """夜盤會重寫 live_events.json：同一天（15:00 後的日盤收盤日；凌晨則是前一個日盤）的盤中大單／訊號、
    個股收盤價、加權／櫃買指數要留著，網站在晚上收盤快照進來前才不會退回前一天的資料。回傳保留的日期。"""
    try:
        with open(EVENTS_PATH, encoding="utf-8") as f:
            prev = json.load(f)
    except (OSError, ValueError):
        return None
    d = prev.get("date")
    day0 = (now - timedelta(hours=5)).date()          # 凌晨 03:00 那段算前一天
    if not d or d < (day0 - timedelta(days=4)).isoformat() or d > now.date().isoformat():
        return None
    if not (prev.get("events") or prev.get("quotes")):
        return None
    mon.events = list(prev.get("events") or [])
    mon.quotes = dict(prev.get("quotes") or {})
    mon.hedge = prev.get("hedge")
    mon.preopen = prev.get("preopen")          # 開盤前報告、封板追蹤也留著（以前夜盤一啟動就清掉，2026-12-25）
    _load_seal(mon, prev)
    ix = prev.get("index") or {}
    mon.index, mon.otc = ix.get("twse") or mon.index, ix.get("tpex") or mon.otc
    mon.rebound_info = ix.get("rebound")
    return d


def night_end(now):
    """夜盤監控的結束時間：15:00 後啟動→隔天 05:05；凌晨啟動→當天 05:05；白天啟動→None（不在夜盤時段）。"""
    if now.hour >= 15:
        return (now + timedelta(days=1)).replace(hour=5, minute=5, second=0, microsecond=0)
    if now.hour < 5 or (now.hour == 5 and now.minute < 5):
        return now.replace(hour=5, minute=5, second=0, microsecond=0)
    return None


def resolve_ex(T):
    """自訂代號不知道上市還上櫃：兩種都問，MIS 查不到的會回空。"""
    ex = []
    for code, t in T.items():
        for m in ([t["ex"]] if t.get("ex") else ["tse", "otc"]):
            ex.append(f"{m}_{code}.tw")
    return ex + ["tse_t00.tw", "otc_o00.tw"]   # 加權＋櫃買指數：大盤判斷＋網站即時顯示


_NFILT = None


DISC_RULES = (("⏸️", "", "不進"), ("🎯", "進場確認", "進場確認"), ("🚫", "依規則不追", "跳空不追"),
              ("🛑", "", "停損"), ("🔒", "保本出場", "保本出場"), ("🔒", "停損上移", "停損上移"),
              ("✅", "先出一半", "出一半"), ("✅", "到達目標", "到目標（參考）"), ("🏁", "", "移動停利"))


def count_discipline(stats, text):
    """紀律下單通知分項計數（2026-12-27）：偵錯報告 discipline 欄，例行檢查逐項核對用。
    依開頭符號＋關鍵字判斷；不論 Discord 是否送出（篩選、失敗）都算。"""
    t = text or ""
    for mk, kw, name in DISC_RULES:
        if t.startswith(mk) and kw in t:
            d = stats.setdefault("discipline", {})
            d[name] = d.get(name, 0) + 1
            return


def scan_note(filt):
    """啟動訊息裡全市場掃描那一句：關掉推播的項目寫明只記錄（2026-12-31 使用者停推大單打入、連買連賣）。"""
    names = (("flow", "大單打入"), ("streak", "連買連賣"))
    on, off = ([n for k, n in names if nf.allow(filt, k) is want] for want in (True, False))
    return "；全市場約每分鐘掃一次" + ("，推" + "、".join(on) if on else "") + ("，" + "、".join(off) + "只記錄不推播" if off else "")


def dc_send(text, stats, event=None, meta=None, category=None):
    """分類路由（2026-12-23）：當沖/我的追蹤/大單訊號/反彈訊號/隔日沖/盤前盤後，每則只送一個頻道。
    event/meta 給通知篩選用：不符合不推、計 filtered，記錄照常。"""
    global _NFILT
    if _NFILT is None:
        _NFILT = nf.load_filter()
    if not event:   # 無 event 的推播也納入篩選：依分類/內容推斷（2026-12-23 推播 bug 修復）
        t = text or ""
        event = ({"report": "report", "overnight": "overnight", "watch": "price_alert"}.get(category)
                 or ("system" if any(k in t for k in ("即時監控啟動", "即時監控結束", "即時監控：", "啟動失敗")) else None)
                 or ("report" if "訊號結果" in t or "夜盤異常" in t else None)
                 or ("exit" if "買回" in t or "出場" in t else None)
                 or ("gap" if "跳空" in t or "竭盡" in t else None)
                 or nf.classify_text(t))
    if event and not nf.allow(_NFILT, event, meta):
        stats["filtered"] = stats.get("filtered", 0) + 1
        return False
    cat, label, url = output.dc_route(category, event=event, text=text)
    if not url:
        stats["dc_skipped"] += 1
        return False
    try:
        output.post_discord(output.dc_tag(text, cat, url=url), username=label, url=url, category=cat)
        stats["sent"] += 1
        stats.setdefault("sent_by_category", {})[cat] = stats.get("sent_by_category", {}).get(cat, 0) + 1
        return True
    except Exception as ex:  # noqa: BLE001
        stats["dc_fail"] += 1
        stats["last_dc_error"] = redact(repr(ex))[:200]
        general = os.environ.get("DISCORD_WEBHOOK_URL")
        if output.valid_webhook(general) and url != general:
            # 分類頻道 webhook 失效（被刪/網址錯）時改送 ⚡當沖；部分失敗只送未送段落不重複
            rest = ex.remaining if isinstance(ex, output.PartialSendError) else output.dc_tag(text, cat)
            try:
                output.post_discord(rest + f"\n⚠️ {label}頻道送失敗，改送⚡當沖頻道",
                                    username=label, url=general)
                stats["sent"] += 1
                stats["alerts_fallback"] = stats.get("alerts_fallback", 0) + 1
                return True
            except Exception as ex2:  # noqa: BLE001
                stats["dc_fail"] += 1
                stats["last_dc_error"] = redact(repr(ex2))[:200]
        return False


def feed_dc_category(text, target=None):
    """feed 訊息路由：到價進⭐；純追蹤股（非當日候選）的漲跌幅也進⭐，候選維持⚡。"""
    if "到價" in text or "關鍵價位" in text:
        return "watch"
    if "漲跌幅" in text and not (target or {}).get("side"):
        return "watch"
    return None


def activation_text(lines):
    """追蹤提醒啟用合併成一則（2026-12-24 降噪，不再一檔一則）。"""
    return f"🔔 追蹤提醒已啟用（{len(lines)} 檔）\n" + "\n".join(lines) if lines else None


class OvernightBatch:
    """隔日沖初篩每 10 分鐘合併一則（2026-12-24 降噪）；跌停放空只計數、只列網站。"""

    def __init__(self, interval_sec=600):
        self.interval_sec, self.pending, self.first_ts, self.short_count = interval_sec, [], None, 0

    def add(self, items, now_ts):
        if items and self.first_ts is None:
            self.first_ts = now_ts
        self.pending.extend(items or [])

    def flush(self, now_ts, force=False):
        if not self.pending or (not force and self.first_ts is not None and now_ts - self.first_ts < self.interval_sec):
            return None
        items, self.pending, self.first_ts = self.pending, [], None
        push = [f for f in items if len(f) < 3 or f[2] != "short"]
        self.short_count += len(items) - len(push)
        if not push:
            return None
        push.sort(key=lambda f: -f[0])
        text = ("🌙 隔日沖點位進場（初篩，盤後正式名單才結算；收盤進場、隔日開盤出）\n"
                + "\n".join(f[1] for f in push[:8])
                + (f"\n…另 {len(push) - 8} 檔見網站" if len(push) > 8 else "")
                + (f"\n（跌停放空 {self.short_count} 檔未驗證，只列網站不推播）" if self.short_count else ""))
        self.short_count = 0
        return text


def hm(s, base):
    h, m = map(int, s.split(":"))
    return base.replace(hour=h, minute=m, second=0, microsecond=0)


class GapWatch:
    """跳空做空。
    竭盡缺口（short_mode=exhaust，預設）：開盤抓昨漲停股的開盤價，漲 5%～9.5% 的「上膛」；盤中跌回昨收（補掉缺口）
    就推播在昨收放空、收盤買回。大盤在暫停行情（多頭趨勢）就整天不做。
    open 模式（舊）：開盤漲 7%～9.5% 直接開盤放空。13:20 提醒收盤出場。"""

    def __init__(self, gap, today):
        from .screen import gap_active
        self.gap = gap if gap and gap.get("universe") else None
        self.opens, self.picked, self.done, self.today = {}, [], False, today
        self.pending = [u["symbol"] for u in (self.gap or {}).get("universe", [])]
        self.ex = {u["symbol"]: ("tse" if u["market"] == "TWSE" else "otc") for u in (self.gap or {}).get("universe", [])}
        self.exhaust = ((self.gap or {}).get("rules") or {}).get("short_mode") == "exhaust"
        self.active = gap_active(self.gap) if self.gap else False
        self.armed, self.announced, self.closed = [], False, False

    def restore(self, events, T):
        """同一天重啟：把已觸發的單從紀錄接回來，不重複通知、13:20 也還會提醒出場。"""
        for e in events:
            if e.get("type") != "gap" or e.get("code") not in self.ex:
                continue
            u = next(x for x in self.gap["universe"] if x["symbol"] == e["code"])
            self.picked.append({**u, "side": e.get("side"), "gap": e.get("pct"), "open": e.get("z"),
                                **({"entry": e.get("z")} if self.exhaust else {})})
            T[e["code"]] = {"name": e.get("name", ""), "side": "gap", "ex": self.ex[e["code"]]}

    def _fetch(self, mis, codes):
        out = {}
        for i in range(0, len(codes), 40):
            try:
                _raw, arr = mis.fetch([f"{self.ex[c]}_{c}.tw" for c in codes[i:i + 40]])
            except Exception:  # noqa: BLE001
                continue
            for m in arr or []:
                q = parse_msg(m)
                if q.get("code"):
                    out[q["code"]] = q
        return out

    def scan(self, mis, now):
        """開盤：抓還沒開盤價的。open 模式回傳新入選的單；exhaust 模式更新 self.armed、回傳 []。"""
        from .screen import gap_picks, exhaust_armed
        if not self.gap or self.done:
            return []
        todo = [c for c in self.pending if c not in self.opens]
        for c, q in self._fetch(mis, todo).items():
            if q.get("o"):
                self.opens[c] = {"open": q["o"]}
        if now.strftime("%H:%M") >= "09:02" or len(self.opens) >= len(self.pending):
            self.done = True
        if self.exhaust:
            self.armed = exhaust_armed(self.gap, self.opens) if self.active else []
            return []
        gl, gs = gap_picks(self.gap, self.opens)
        have, n, new = {p["symbol"] for p in self.picked}, self.gap["rules"]["max_per_side"], []
        for side, lst in (("long", gl), ("short", gs)):
            room = n - sum(p["side"] == side for p in self.picked)
            new += [p for p in lst if p["symbol"] not in have][:max(0, room)]
        self.picked += new
        return new

    def watch(self, mis, now):
        """竭盡缺口：上膛的股票跌到昨收（含以下）就觸發；最多 max_per_side 檔，13:00 後不再進場。"""
        if not self.armed or self.closed:
            return []
        if now.strftime("%H:%M") >= "13:00":
            self.closed = True
            return []
        have = {p["symbol"] for p in self.picked}
        wait = [u for u in self.armed if u["symbol"] not in have]
        room = self.gap["rules"]["max_per_side"] - len(self.picked)
        if not wait or room <= 0:
            self.closed = room <= 0
            return []
        qs = self._fetch(mis, [u["symbol"] for u in wait])
        new = []
        for u in wait:
            q = qs.get(u["symbol"]) or {}
            z, lo = None if q.get("est") else q.get("z"), q.get("l")   # 買賣中間價不是成交價，不能拿來觸發
            if (z and z <= u["prevClose"]) or (lo and lo <= u["prevClose"]):
                new.append({**u, "entry": u["prevClose"], "px": z})
        new = new[:room]
        self.picked += new
        return new

    def armed_text(self):
        reg = (self.gap or {}).get("regime") or {}
        if not self.active:
            return f"🎯 竭盡缺口做空：大盤{reg.get('label', '')}（離 20 日線 {reg.get('dist', 0):+.1f}%），今天暫停"
        if not self.armed:
            return "🎯 竭盡缺口做空：今天沒有「昨漲停、開盤漲 5%～9.5%」的股票，今天不做"
        rows = [f"　{u['symbol']} {u['name']} 開 {u['open']:g}（{u['gap']:+.2f}%）→ 跌到 {u['prevClose']:g} 才空" for u in self.armed]
        return (f"🎯 竭盡缺口做空・監控中（大盤{reg.get('label', '—')}）：昨漲停、開高 5%～9.5%，盤中跌回昨收就通知\n" + "\n".join(rows))

    @staticmethod
    def text(picks, late=False):
        if picks and picks[0].get("entry") is not None:   # 竭盡缺口觸發
            rows = [f"🟩 {p['symbol']} {p['name']} 跌回昨收 {p['prevClose']:g}（開盤 {p['gap']:+.2f}%，現價 {p.get('px') or '—'}）" for p in picks]
            return ("🎯 竭盡缺口做空觸發：在昨收附近放空、13:25～13:30 收盤買回（每檔 1 張）\n" + "\n".join(rows)
                    + "\n新口徑績效樣本不足、觀察中；單筆仍可能虧，請控制部位")
        row = lambda p: f"{p['symbol']} {p['name']} 開 {p['open']:g}（{p['gap']:+.2f}%，昨收 {p['prevClose']:g}）"
        return ("🎯 開盤跳空做空" + ("（補充：較晚開出）" if late else "") + "：開盤漲 7%～9.5% → 開盤賣、收盤買回（每檔 1 張，13:25～13:30 收盤集合競價出場）\n"
                + "\n".join("🟩 " + row(p) for p in picks)
                + "\n⚠️ 樣本不足、觀察中（收盤常鎖漲停買不回），請控制部位")



def preopen_report(mk, picks, trial=None):
    """開盤前報告：美股收盤/VIX/台指期夜盤/試撮漲跌家數/綜合偏向/今日候選。查不到寫查不到。"""
    o = (mk or {}).get("outlook") or {}
    us = o.get("us") or {}
    def pct(v):
        return f"{v:+.2f}%" if isinstance(v, (int, float)) else "查不到"
    lines = ["🌅 開盤前報告"]
    names = [("^SOX", "費半"), ("^NDQ", "Nasdaq"), ("^SPX", "S&P 500"), ("TSM.US", "台積電ADR"), ("^VIX", "VIX")]
    lines.append("美股收盤：" + "、".join(f"{n} {pct((us.get(k) or {}).get('chg'))}" for k, n in names))
    lines.append(f"台指期夜盤：{pct(o.get('night_chg'))}")
    if trial:   # 查不到不顯示該行（2026-12-24 使用者：固定查不到就刪行）
        lines.append(f"試撮漲跌家數（收錄清單）：上漲 {trial['up']}、下跌 {trial['down']}、平盤 {trial['flat']}")
    b = o.get("bias") or {}
    lines.append(f"綜合偏向：{b.get('label', '查不到')}（{b.get('score', '—')}）")
    pk = (picks or {}).get("picks") or []
    sk = (picks or {}).get("shorts") or []
    def _cand(x):
        rr = x.get("riskReward")
        warn = " ⚠️風報比<1 不對不進" if isinstance(rr, (int, float)) and rr < 1 else ""
        return f"{x.get('symbol')} {x.get('name', '')}" + (f"（風報比 {rr:g}{warn}）" if isinstance(rr, (int, float)) else warn)
    # 做多／做空分兩行（2026-12-28：只列做多寫「今日候選：無」，做空 2 檔沒列、易誤讀）
    lines.append("今日做多候選" + ("（做多先只觀察）" if pk and (picks or {}).get("longObserve") else "") + "：" + ("、".join(_cand(x) for x in pk[:5]) if pk else "無"))
    lines.append("今日做空候選" + ("（做空先只觀察）" if sk and (picks or {}).get("shortObserve") else "") + "：" + ("、".join(_cand(x) for x in sk[:5]) if sk else "無"))
    lines.append("資料來源：Yahoo Finance／證交所 MIS／公杯會盤後資料；資料整理，非投資建議。")
    return "\n".join(lines)

def load_universe_stocks(data_dir):
    """收錄清單：優先讀 stocks.json（2026-12-22 分檔後），沒有再退回舊版 market.json 的 stocks。"""
    for name in ("stocks.json", "market.json"):
        try:
            with open(os.path.join(data_dir, name), encoding="utf-8") as f:
                stocks = json.load(f).get("stocks") or []
            if stocks:
                return stocks
        except (OSError, ValueError):
            continue
    return []

def run_live(cfg, args, sleep=time.sleep, now_fn=lambda: datetime.now(TZ), mis=None):
    run = Run("live")
    lc = live_cfg(cfg)
    stats = {"polls": 0, "fail": 0, "max_streak": 0, "alerts": 0, "sent": 0, "dc_fail": 0, "dc_skipped": 0, "last_error": None, "last_dc_error": None}
    run.stats = stats
    today = now_fn()
    if today.strftime("%Y-%m-%d") in cfg.get("skip_dates", []) or today.weekday() >= 5:
        run.note("今天不是交易日，不啟動即時監控")
        return finish(run, stats)
    start, opening, end = hm(lc["start"], today), hm(lc["open"], today), hm(lc["end"], today)
    if today >= end:  # 排程延遲或收盤後才手動執行：不要再送「啟動／結束」兩則空通知
        run.note(f"已過 {lc['end']} 收盤監控時間，不啟動")
        return finish(run, stats)
    with run.step("load_targets", critical=True) as st:
        picks = read_picks()
        T = load_targets(cfg, d=picks)
        attach_avg(T)
        _g = picks.get("gap") if picks.get("tradeDate") == today.strftime("%Y-%m-%d") else None
        if _g:   # 用現行規則（策略調整後，已產生的候選池也跟著用新規則）
            from .screen import gap_cfg
            _g = {**_g, "rules": {**_g.get("rules", {}), **{k: v for k, v in gap_cfg(cfg).items() if k not in ("enabled", "price_min", "value20_min")}}}
        gw = GapWatch(_g, today)
        st.info("跳空候選池", len(gw.pending))
        st.info("跳空模式／行情", {"模式": "竭盡缺口" if gw.exhaust else "開盤", "行情": ((_g or {}).get("regime") or {}).get("label"), "啟用": gw.active})
        st.info("大單門檻（萬元）", {c: round(Monitor(T, lc).thr(c, "big") / 1e4) for c in T})
        st.info("候選日期", picks.get("tradeDate"))
        st.info("監控檔數", len(T))
        stale = bool(picks) and picks.get("tradeDate") != today.strftime("%Y-%m-%d")
        if stale:
            st.warn(f"picks.json 是 {picks.get('tradeDate')} 的候選，不是今天的", "早上 screen 可能還沒跑完或失敗；看 debug-screen.html")
        st.info("名單", {c: (t["side"] or "自訂") for c, t in T.items()})
        if not T:
            st.warn("沒有候選可監控（強偏空歸零或無候選）", "仍啟動：只供應指數與全清單即時股價給網站，不發個股通知")
    if run.failed_critical():
        return finish(run, stats)
    mon, mis, exch = Monitor(T, lc), mis or Mis(), resolve_ex(T)
    gap = gap_text(today.strftime("%Y-%m-%d"), today, opening)
    if load_day(mon, today.strftime("%Y-%m-%d")):
        run.note(f"去重狀態讀回 {len(mon.sent)} 筆（重啟不重推）")
    # 網站即時股價：收錄清單（stocks.json 的股票，舊版在 market.json）分批抓 MIS，約每分鐘更新一輪
    uni_chunks = []
    STOCKS = {}
    _mk = {}
    try:
        with open(os.path.join(os.path.dirname(EVENTS_PATH), "market.json"), encoding="utf-8") as f:
            _mk = json.load(f)   # 開盤前報告用核心資料（偏向/波段等）
    except Exception:
        _mk = {}
    mon.rb = rebound_list.watch_list(_mk.get("rebound"), today.strftime("%Y-%m-%d"), cfg.get("skip_dates", ()))
    run.note(f"跌深好股到價提醒：{len(mon.rb)} 檔")
    try:
        _uni = load_universe_stocks(os.path.dirname(EVENTS_PATH))
        STOCKS = {str(x.get("code")): x for x in _uni}
        _codes = [f"{'tse' if s.get('mkt') == 'TWSE' else 'otc'}_{s['code']}.tw"
                  for s in _uni if s.get("code") and s["code"] not in T]
        for s in _uni:
            t5 = [x for x in (s.get("t") or [])[-5:] if x]
            mon.uinfo[s.get("code")] = {"name": s.get("name"), "x": s.get("x") or [], "dt": (s.get("e") or {}).get("dt", True),
                                        "dts": (s.get("e") or {}).get("dts", False),
                                        "avgVal": sum(t5) / len(t5) * 1e6 if t5 else None}   # t：成交值（百萬元）
        # 跌深好股看 20 日均成交值、收錄清單看 5 日，量縮的會只在前者（12/30 有 8 檔整天沒報價）：補抓報價，只用來比對到價提醒
        _add = {c: r for c, r in mon.rb.items() if c not in STOCKS and c not in T}
        mon.rb_only = set(_add)
        _codes += [f"{m}_{c}.tw" for c, r in _add.items()   # 接在最後一批後面，多半不用多開一批
                   for m in ({"TWSE": ["tse"], "TPEX": ["otc"]}.get(r.get("mkt")) or ["tse", "otc"])]
        uni_chunks = [_codes[i:i + SCAN_BATCH] for i in range(0, len(_codes), SCAN_BATCH)]
        run.note(f"跌深好股不在收錄清單、另外加抓報價：{len(_add)} 檔" + (f"（{'、'.join(_add)}）" if _add else ""))
        try:
            mon.prof = load_profiles(today.strftime("%Y-%m-%d"), win=lc["pick_win_sec"] // 60)
            run.note(f"同時段量能基準：{len(mon.prof)} 檔（近 5 日 1 分 K；沒有的用近 5 日均量 ÷ 54）")
        except Exception as ex:  # noqa: BLE001
            mon.prof = {}
            run.note(f"同時段量能基準讀取失敗：{ex!r}"[:200])
    except Exception:  # noqa: BLE001  拿不到清單就只供應監控名單的即時價
        uni_chunks = []
    # 追蹤個股到價提醒：開盤前先同步清單並展開關鍵價位，不要等開盤後輪詢才啟用（會漏開盤觸價）
    _al0 = fetch_alerts()
    if _al0:
        for _a in _al0:
            lc["price_alerts"] += expand_alert(_a, STOCKS, cfg)
            T.setdefault(_a["code"], {"name": _a.get("name", ""), "side": None, "ex": None})
        exch = resolve_ex(T)
        run.note(f"追蹤到價提醒開盤前同步：{len(_al0)} 檔、{len(lc['price_alerts'])} 個價位")
    if now_fn() < start:
        # 台指期 08:45 開盤：等待期間先抓期貨分K寫即時檔，開盤立即更新
        fut_open = hm("08:45", today)
        run.note(f"等到 {lc['start']} 才開始個股監控；08:45 起先更新台指期")
        sent_preopen = (getattr(mon, "preopen", None) or {}).get("date") == today.strftime("%Y-%m-%d")   # 開盤前重啟：報告已發過就不再發一次
        while now_fn() < start:
            if now_fn() >= fut_open and not sent_preopen:
                sent_preopen = True
                trial = None
                try:
                    up = down = flat = 0
                    for chunk in uni_chunks:
                        _, arr = mis.fetch(chunk)
                        for m in arr:
                            if m.get("c") in mon.rb_only:   # 試撮家數照舊只算收錄清單
                                continue
                            try:
                                z, y = float(m.get("z")), float(m.get("y"))
                            except (TypeError, ValueError):
                                continue
                            if z > y: up += 1
                            elif z < y: down += 1
                            else: flat += 1
                    if up + down + flat:
                        trial = {"up": up, "down": down, "flat": flat}
                except Exception:  # noqa: BLE001 試撮抓不到就寫查不到
                    trial = None
                mon.preopen = {"date": today.strftime("%Y-%m-%d"), "text": preopen_report(_mk, picks, trial)}
                dc_send(mon.preopen["text"], stats, category="report")
                write_events(mon, today.strftime("%Y-%m-%d"), now_fn().timestamp())
            if now_fn() >= fut_open:
                q = fetch_fut_quote(cfg, "day")
                if q:
                    mon.feed_fut(q, now_fn().timestamp())
                    write_events(mon, today.strftime("%Y-%m-%d"), now_fn().timestamp())
                sleep(30)
            else:
                sleep(max(1.0, min(30.0, (fut_open - now_fn()).total_seconds())))
    with run.step("mis_probe", critical=True) as st:
        try:
            raw, arr = mis.fetch(exch)
        except Exception as ex:  # noqa: BLE001
            st.info("連線過程", getattr(mis, "notes", []))
            die(st, f"連不上 MIS：{redact(repr(ex))[:300]}", "看「連線過程」知道是首頁還是 API 網址出錯；404=網址改了，403/連線逾時=被擋")
        run.save_raw("mis_probe", raw)
        st.info("連線過程", getattr(mis, "notes", []))
        st.info("回傳筆數", len(arr))
        st.info("第一筆（欄位）", arr[0] if arr else None)
        if not arr:
            die(st, "MIS 回傳空資料", "可能休市、被擋或代號格式錯；看 debug/raw/ 的原始回應")
        got = {m.get("c") for m in arr}
        missing = [c for c in T if c not in got]
        if missing:
            st.warn(f"這些代號 MIS 沒回資料：{missing}", "確認代號與上市／上櫃")
    if run.failed_critical():
        if os.environ.get("LIVE_RESTART", "0") == "0":   # 看門程式會自己重試，不要每次都推
            dc_send("⚠️ 即時監控啟動失敗：連不上 MIS，正在自動重試", stats)
        return finish(run, stats)
    head = (("⚠️ 注意：候選不是今天的（picks.json 日期 " + str(picks.get("tradeDate")) + "）\n" if stale else "") +
            f"📡 即時監控啟動：{len(T)} 檔（做多 {sum(1 for t in T.values() if t['side'] == 'long')}、做空 "
            f"{sum(1 for t in T.values() if t['side'] == 'short')}、自訂 {sum(1 for t in T.values() if not t['side'])}），"
            f"到 {lc['end']}。通知：接近進場／進場／停損／目標、漲跌幅 ±{'/'.join(map(str, lc['pct_steps']))}%、"
            f"{lc['big_window_sec']}秒大額成交與委買賣大單（門檻依各檔均量調整）；做多策略 09:05 後、做空訊號 09:15 後。" + observe_note(cfg) + (scan_note(nf.load_filter()) + ("；09:10～12:30 盤中選股訊號（量比 ≥ 3＋主動買賣一面倒）" if lc["pick"] else "") + "。" if lc["flow"] and uni_chunks else ""))
    last_report, quiet_polls, streak, alerted = now_fn(), 0, 0, False
    overnight_batch = OvernightBatch()
    on_prev = prev_overnight(today.strftime("%Y-%m-%d")) if (cfg.get("overnight") or {}).get("exit_notify", True) else None
    once = lambda key: ("once", key) not in mon.sent and not mon.sent.add(("once", key))   # 一天只發一次的通知；記在 sent 裡，重啟不重發
    gw.restore(mon.events, T)
    if gw.picked:
        exch = resolve_ex(T)
    scan = new_scan()
    scanner = Scanner(mon, mis, uni_chunks, now_fn, scan, lc["scan_sec"]) if uni_chunks else None
    asker = ThreadPoolExecutor(1) if hasattr(mis, "fetch_once") else Inline()
    card = StatusCard(mon, scanner, stats, head, today.strftime("%Y-%m-%d"))
    if not card.push(now_fn().timestamp()):
        dc_send(head, stats)
    if gap:
        dc_send(gap, stats)

    def push_scan():
        """收掃描結果；有符合的當下就推，不等其他批或下一輪。"""
        for r in scanner.pump() if scanner and stats["polls"] else []:
            bts, (flows, ups, stks, ons) = r["ts"], r["out"]
            if flows:   # 同一批合併成一則，避免洗版
                flows.sort(key=lambda f: f[0])
                stats["alerts"] += nf.allow(nf.load_filter(), "flow")   # 停推的不算進「通知幾則」
                stats["flows"] = stats.get("flows", 0) + len(flows)
                push_now("💥 大單打入（盤中選股提示，未回測，只供參考）\n" + "\n".join(f[1] for f in flows[:lc["flow_max_lines"]])
                         + (f"\n…另 {len(flows) - lc['flow_max_lines']} 檔見網站" if len(flows) > lc["flow_max_lines"] else ""), r, event="flow")
            overnight_batch.add(ons, bts)   # 每 10 分鐘合併一則；13:20 強制送出未滿窗批次
            if stks:
                stks.sort(key=lambda f: f[0])
                stats["alerts"] += nf.allow(nf.load_filter(), "streak")
                stats["streaks"] = stats.get("streaks", 0) + len(stks)
                push_now("🔥 大單連買／連賣訊號（未回測，只供參考）\n" + "\n".join(f[1] for f in stks[:8])
                         + (f"\n…另 {len(stks) - 8} 檔見網站" if len(stks) > 8 else ""), r, event="streak")
            if ups:
                _nf = nf.load_filter()
                # 篩選：預設空不推；選股多只推 09:00-11:00（下午 PF 0.51，2026-12-24 B 核心），記錄結算照常
                ups = [f for f in ups if nf.allow(_nf, "pick_long" if f[0] == "long" else "pick_short")
                       and not (f[0] == "long" and mon._mins(bts) >= 120)]
            if ups:
                ups.sort(key=lambda f: f[0])
                stats["alerts"] += 1
                stats["picks"] = stats.get("picks", 0) + len(ups)
                n = lc["pick_max_lines"]
                push_now("📈 盤中選股訊號（剛創新高／破新低＋量比 ≥ 3＋主動買賣一面倒，未回測，只供參考）\n" + "\n".join(f[1] for f in ups[:n])
                         + (f"\n…另 {len(ups) - n} 檔見網站" if len(ups) > n else ""), r, category="daytrade")
            push_rb()

    def push_now(text, r, **kw):
        if dc_send(text + "\n" + r["times"], stats, **kw):
            scan["lag"].append(now_fn().timestamp() - r["ts"])
        print("🔔", text)

    def push_rb():
        items, mon.rb_new = mon.rb_new, []
        for event, text in rebound_list.push_texts(items):   # 跌深好股到價（2026-12-29），同一批同一種合併成一則
            stats["alerts"] += 1
            dc_send(text, stats, event=event)
            print("🔔", text)

    def bg(fn, *a):
        """會等網路的事放到旁邊做，等的時候照樣收掃描結果、推播。一次只有一件，主連線不會同時被兩邊用。"""
        f = asker.submit(fn, *a)
        while not f.done():
            push_scan()
            wait([f], timeout=TICK)
        return f.result()

    while now_fn() < end:
        beat()
        t0 = now_fn()
        if t0 < opening:  # 09:00 前是試撮，價格不是成交價，不輪詢也不通知
            sleep(min(lc["poll_sec"], max(1.0, (opening - t0).total_seconds())))
            continue
        try:
            raw, arr = bg(mis.fetch, exch)
        except Exception as ex:  # noqa: BLE001
            stats["fail"] += 1
            streak += 1
            stats["max_streak"] = max(stats["max_streak"], streak)
            stats["last_error"] = redact(repr(ex))[:300]
            slot = f"{t0.hour:02d}:{t0.minute // 10}0"  # 失敗集中在哪個 10 分鐘時段
            stats.setdefault("fail_slots", {})[slot] = stats.get("fail_slots", {}).get(slot, 0) + 1
            mis.ready = False
            if streak >= lc["max_failures"]:
                if stats["polls"] == 0:
                    dc_send(f"⚠️ 即時監控：連續失敗 {streak} 次、從未成功，已停止，請看除錯報告", stats)
                    break
                if not alerted:
                    alerted = True
                    dc_send(f"⚠️ 即時監控：MIS 連續失敗 {streak} 次，持續重試中（{stats['last_error'][:120]}）", stats)
            arr = None
        if arr is not None:
            if alerted:
                dc_send(f"✅ 即時監控：MIS 恢復連線（中斷 {streak} 次）", stats)
            streak, alerted = 0, False
            stats["polls"] += 1
            ts = now_fn().timestamp()
            active = False
            for m in arr:
                if m.get("c") == "t00":
                    mon.index = parse_msg(m)
                    continue
                if m.get("c") == "o00":
                    mon.otc = parse_msg(m)
                    continue
                try:  # 單筆格式怪異只略過那一筆，不要整輪作廢
                    q = parse_msg(m)
                    texts = mon.feed(q, ts)
                except Exception as ex:  # noqa: BLE001
                    stats["last_error"] = redact(f"parse {m.get('c')}: {ex!r}")[:300]
                    continue
                active = active or q["v"] > 0
                mon.rb_check(q, ts)
                for text in texts:
                    stats["alerts"] += 1
                    count_discipline(stats, text)
                    dc_send(text, stats, category=feed_dc_category(text, T.get(q["code"])), event=nf.classify_text(text))
                    print("🔔", text)
            for text in mon.rebound(ts):
                stats["alerts"] += 1
                dc_send(text, stats, category="rebound", event="rebound")
                print("🔔", text)
            quiet_polls = 0 if active else quiet_polls + 1
            if quiet_polls * lc["poll_sec"] > 900 and now_fn() > opening + timedelta(minutes=15):
                run.note("開盤後 15 分鐘仍沒有任何成交量：可能休市，提早結束")
                break
            if gw.gap and not gw.done and now_fn() >= opening + timedelta(seconds=20):
                late = bool(gw.picked)
                new = bg(gw.scan, mis, now_fn())
                for p in new:
                    T[p["symbol"]] = {"name": p["name"], "side": "gap", "ex": gw.ex[p["symbol"]]}
                    mon._event(ts, type="gap", code=p["symbol"], name=p["name"], side=p["side"], z=p["open"], pct=p["gap"])
                if new:
                    exch = resolve_ex(T)
                    stats["alerts"] += 1
                    dc_send(GapWatch.text(new, late), stats, event="gap")
                elif gw.exhaust and gw.done and not gw.announced:
                    gw.announced = True
                    if once("gap_armed"):
                        dc_send(gw.armed_text(), stats, event="gap")
                elif not gw.exhaust and gw.done and not gw.picked and once("gap_none"):
                    dc_send("🎯 開盤跳空做空：今天沒有開盤漲 7%～9.5% 的股票，今天不做", stats)
            if gw.exhaust and gw.armed and not gw.closed:
                new = bg(gw.watch, mis, now_fn())
                for p in new:
                    T[p["symbol"]] = {"name": p["name"], "side": "gap", "ex": gw.ex[p["symbol"]]}
                    mon._event(ts, type="gap", code=p["symbol"], name=p["name"], side="short", z=p["entry"], pct=p["gap"], px=p.get("px"))
                if new:
                    exch = resolve_ex(T)
                    stats["alerts"] += 1
                    dc_send(GapWatch.text(new), stats, event="gap")
            if gw.picked and now_fn() >= hm("13:20", today) and once("gap_exit"):
                rows = []
                for p in gw.picked:
                    z = (mon.state.get(p["symbol"]) or {}).get("z") or (mon.quotes.get(p["symbol"]) or {}).get("p")
                    e = p.get("entry") or p["open"]
                    r = ((z / e - 1) * 100 if p["side"] == "long" else (e / z - 1) * 100) if z else None
                    rows.append(f"{'空' if p['side'] == 'short' else '買'} {p['symbol']} {p['name']} 進 {e:g} → 現 {z if z else '—'}" + (f"（{r:+.2f}%）" if r is not None else ""))
                dc_send("⏰ " + ("竭盡缺口" if gw.exhaust else "開盤跳空") + "做空部位：13:25～13:30 收盤集合競價買回\n" + "\n".join(rows), stats, category="daytrade")
            if on_prev and now_fn() >= opening + timedelta(seconds=180) and once("on_ro"):   # 隔日沖：開盤後約 3 分鐘（全市場報價輪完一輪）發開盤出場
                text = overnight_exit_text(on_prev, mon.quotes, "ro")
                if text:
                    stats["alerts"] += 1
                    dc_send(text, stats, category="overnight")
            if now_fn() >= hm("13:20", today) and once("day_exit"):   # 13:20 收盤出場提醒：當沖部位＋急跌翻紅隔日沖
                for text, _cat in ((daytrade_exit_text(mon), "daytrade"),
                                   (overnight_exit_text(on_prev, mon.quotes, "rc") if on_prev else None, "overnight")):
                    if _cat == "daytrade":   # 13:20 出場提醒：記下有沒有部位、有沒有送出（2026-12-27）
                        stats["day_exit"] = {"rows": text.count("\n") if text else 0, "sent": False}
                    if text:
                        stats["alerts"] += 1
                        ok = dc_send(text, stats, category=_cat)
                        if _cat == "daytrade":
                            stats["day_exit"]["sent"] = bool(ok)
            if stats["polls"] % 2 == 1:   # 台指期約每 30 秒抓一次（網站即時圖用）
                mon.feed_fut(bg(fetch_fut_quote, {**cfg, "timeout": 10}), ts)   # 預設 30 秒太久，會卡住候選股的停損檢查
            if stats["polls"] % 4 == 3:   # 到價提醒清單約每分鐘同步一次（盤中新增即生效）
                _al = bg(fetch_alerts)
                if _al is not None:
                    _new_ids = {_a["id"] for _a in _al}
                    _kept, _activated = [], []
                    for _a in lc["price_alerts"]:
                        _pid = _a.get("parent") or _a.get("id")
                        if _pid and _pid not in _new_ids:
                            mon.sent.discard(("pa", _a.get("id")))
                            mon.pa_seen.discard(("pa", _a.get("id")))
                            if not _a.get("parent"):
                                dc_send(f"🔕 到價提醒已刪除：{_a['code']} {_a.get('name', '')} {_a.get('price', 0):g}，不再通知", stats, category="watch")
                        else:
                            _kept.append(_a)
                    lc["price_alerts"] = _kept
                    _have = {_a.get("parent") or _a.get("id") for _a in lc["price_alerts"]}
                    for _a in _al:
                        _lvs = [] if _a["id"] in _have else expand_alert(_a, STOCKS, cfg)
                        if not _lvs:
                            continue
                        lc["price_alerts"] += _lvs
                        _have.add(_a["id"])
                        if _a["code"] not in T:
                            T[_a["code"]] = {"name": _a.get("name", ""), "side": None, "ex": None}
                            exch = resolve_ex(T)
                        _activated.append(f"{_a['code']} {_a.get('name', '')}" + (
                            "（" + "、".join(f"{x['label']} {x['price']:g}" for x in _lvs) + "）" if _a.get("kind") == "levels"
                            else f" {'突破' if _a['dir'] == 'up' else '跌破'} {_a['price']:g}"))
                    if _activated:
                        dc_send(activation_text(_activated), stats, category="watch")
            push_scan()
            push_rb()
            text = overnight_batch.flush(ts, force=mon._mins(ts) >= 260)
            if text:
                stats["alerts"] += 1
                dc_send(text, stats, event="overnight")
                print("🔔", text)
            write_events(mon, today.strftime("%Y-%m-%d"), ts)   # 每輪更新即時指數檔，網站輪詢讀取
        if card.mon.dc_status["id"] and now_fn().timestamp() >= card.next:
            bg(card.push, now_fn().timestamp())
        if (now_fn() - last_report).total_seconds() > lc["report_every_min"] * 60:
            last_report = now_fn()
            stats["rebound_quotes"] = mon.rb_status()
            stats["scan"], stats["mis"] = scan_summary(scan), mis.summary() if hasattr(mis, "summary") else None
            write_report(run, stats)
            write_events(mon, today.strftime("%Y-%m-%d"))
        # 扣掉這輪花掉的時間；連續失敗時逐步拉長間隔（最多 4 倍），別一直敲被擋的伺服器
        backoff = min(4, 1 + streak // 5)
        wake = max(now_fn() + timedelta(seconds=1), t0 + timedelta(seconds=lc["poll_sec"] * backoff))
        while (left := (wake - now_fn()).total_seconds()) > 0:   # 等下一次輪詢的空檔繼續收掃描結果
            push_scan()
            sleep(min(TICK, left))
    if scanner:
        scanner.close()
    asker.shutdown(wait=True)
    if mon.dc_status["id"]:
        card.push(now_fn().timestamp(), closed=True)
    try:
        fe, pe, se = mon.flow_eval(), mon.flow_eval("pick"), mon.flow_eval("streak")
        ge = mon.flow_eval("sig")   # 策略訊號（sig 十類）結算入 signals（2026-12-23 稽核修復）
        mon.flow_eval("ob_ratio")   # 開盤內外盤觀察：只結算記錄，不推播
        for lab, ev in (("大單打入", fe), ("盤中選股", pe), ("大單連買連賣", se)):
            if ev["long"]["n"] or ev["short"]["n"]:
                msg = "、".join(f"{'多' if k == 'long' else '空'} {v['n']} 則 平均 {v['avg']:+.2f}% 勝率 {v['win']}%"
                               for k, v in ev.items() if v["n"])
                run.note(f"{lab}訊號到收盤（扣成本約 {lc['flow_cost_pct']}%）：{msg}")
                dc_send(f"📊 今日{lab}訊號結果（訊號價→收盤，扣成本約 {lc['flow_cost_pct']}%）：{msg}", stats)
        save_flow(mon, today.strftime("%Y-%m-%d"), fe, pe, ge)  # 無訊號日也存零筆結算，自檢才分得清「無訊號」與「沒結算」
    except Exception as ex:  # noqa: BLE001
        run.note(f"大單訊號結算失敗：{ex!r}"[:200])
    stats["scan"], stats["mis"] = scan_summary(scan), mis.summary() if hasattr(mis, "summary") else None
    stats["rebound_quotes"] = mon.rb_status()
    if mon.pstat:
        run.note("盤中選股診斷：" + "、".join(f"{k} {v}" for k, v in mon.pstat.items()))
    write_events(mon, today.strftime("%Y-%m-%d"))
    try:  # 盤後檢討（暫定）：用盤中最後的開高低收先算，網站 13:35 就看得到；晚上收盤快照進來後換正式版
        from . import review
        quotes = {c: st["ohlc"] for c, st in mon.state.items() if st.get("ohlc")}
        d = read_picks()
        if quotes and d.get("tradeDate") == today.strftime("%Y-%m-%d"):
            rv = review.provisional(cfg, d, quotes)
            if rv:
                run.note(f"暫定盤後檢討：進場 {rv['sum']['trades']}/{rv['sum']['n']}，淨損益 {rv['sum']['net']:+,} 元（每檔 1 張）")
    except Exception as ex:  # noqa: BLE001
        run.note(f"暫定盤後檢討失敗：{ex!r}"[:200])
    save_minutes(mon, today.strftime("%Y-%m-%d"), run)
    for k, word in (("long", "做多"), ("short", "做空")):
        if mon.observed[k]:
            run.note(f"{word}先只觀察：{mon.observed[k]} 則進出場提醒沒有推播")
    nb, nw = sum(e["type"] == "big" for e in mon.events), sum(e["type"] == "wall" for e in mon.events)
    ns = sum(e["type"] == "sig" for e in mon.events)
    if mon.index is None:
        run.note("MIS 沒回加權指數（t00），大盤開低／開高走低判斷停用")
    dc_send(f"📴 即時監控結束：輪詢 {stats['polls']} 次、通知 {stats['alerts']} 則（大額成交 {nb}、委買賣大單 {nw}、策略訊號 {ns}）", stats)
    if getattr(mis, "retry_kinds", None):
        stats["retry_ok"], stats["retry_kinds"] = mis.retry_ok, dict(mis.retry_kinds)
        run.note(f"MIS 暫時性錯誤 {sum(mis.retry_kinds.values())} 次（{mis.retry_kinds}），重試救回 {mis.retry_ok} 輪")
    return finish(run, stats)


# 一批幾檔。12/30 盤中在 GitHub 機器上實測約 1200 次，回應時間跟檔數成正比，10 秒內回得來的比例：
# 20 檔 94%、30 檔 91%、40 檔 88%、60 檔 63%、120 檔只有 21%（中位數要 12 秒左右；收盤後才會快）。間隔 1.5～7 秒看不出差別。
# 所以 12/28 改成的 120 檔盤中八成白等；40 檔分 12 批，一分鐘約問 15 次就能每檔每分鐘更新。
SCAN_BATCH = 40
TICK = 0.5          # 等待時多久看一次掃描結果（秒）


def new_scan():
    return {"asked": 0, "ok": 0, "refused": 0, "bad_rows": 0, "seen": {}, "lag": []}


class Inline:
    """沒有多條連線可用時（測試的假來源）直接在原地執行，介面跟 ThreadPoolExecutor 一樣。"""
    @staticmethod
    def submit(fn, *a):
        f = Future()
        try:
            f.set_result(fn(*a))
        except Exception as ex:  # noqa: BLE001
            f.set_exception(ex)
        return f

    def shutdown(self, **kw):
        pass


class Scanner:
    """收錄清單在背景掃描：每一批各自每 every 秒更新一次，各批錯開，失敗的馬上排隊補問，不等下一輪。

    以前是一輪 4 批（每批 120 檔）擠在一起問，問完才回頭檢查候選股；一批失敗常要等下一輪，每檔實際要 1.5～2 分鐘才更新一次。
    只有抓資料在別的執行緒；pump() 由主迴圈在等待時一直呼叫，算訊號都在主執行緒，抓到就算、不必等其他批。
    兩次提問至少隔 SPACING 秒；連續失敗會放慢到 4 倍，對方明確拒絕（401/403/429）先停 1 分鐘，再被拒絕就加倍，最多 5 分鐘。"""
    SPACING, RETRY = 3.0, 3.0

    def __init__(self, mon, mis, chunks, now_fn, scan, every=55, pool=None):
        self.mon, self.chunks, self.now_fn, self.scan, self.every = mon, chunks, now_fn, scan, every
        self.fetch, self.width = getattr(mis, "fetch_once", None) or mis.fetch, getattr(mis, "PARALLEL", 1)
        self.pool = pool or (ThreadPoolExecutor(self.width) if self.width > 1 else Inline())
        self.due, self.retry, self.ok, self.busy = {}, {}, {}, {}   # 每批：該更新的時間、最早可補問的時間、上次成功時間；busy：{future: 批號}
        self.next_at, self.streak, self.refusals, self.data_t, self.start = 0.0, 0, 0, "", 0.0

    def _ask(self, chunk):
        _raw, arr = self.fetch(chunk)
        if not arr:
            raise ValueError("空的 msgArray")
        return self.now_fn().timestamp(), arr   # 用這一批實際抓到的時間，量的增減才對得上秒數

    def _done(self, i, fut, now):
        try:
            ts, arr = fut.result()
        except Exception as ex:  # noqa: BLE001
            self.streak += 1
            self.retry[i] = now + self.RETRY
            if getattr(ex, "code", None) in (401, 403, 429):
                self.scan["refused"] += 1
                self.refusals += 1
                self.next_at = max(self.next_at, now + min(300, 60 * 2 ** (self.refusals - 1)))
            return None
        self.streak = self.refusals = 0
        self.scan["ok"] += 1
        self.scan["seen"].setdefault(i, []).append(ts)
        self.ok[i] = ts
        nxt = self.due[i] + self.every                       # 照原本的時間表走，各批才會一直錯開
        while nxt < ts + self.every / 2:
            nxt += self.every
        self.due[i] = nxt
        mon, out = self.mon, ([], [], [], [])                # 大單打入、盤中選股、大單連買連賣、隔日沖進場
        for m in arr:
            try:
                q = parse_msg(m)
                if q["code"] in mon.rb_only:                 # 只比對跌深好股價位，不進大單、盤中選股、隔日沖，也不算進漲跌家數
                    mon.rb_check(q, ts)
                    continue
                for lst, fn in zip(out, (mon.flow, mon.pick, mon.streak, mon.overnight_entry)):
                    f = fn(q, ts)
                    if f:
                        lst.append(f)
                mon.rb_check(q, ts)
                mon.seal_track(q, ts)                        # 封板追蹤、開盤內外盤：只記錄不推播
                mon.ob_ratio(q, ts)
            except Exception:  # noqa: BLE001  單檔資料怪異只略過那一檔
                self.scan["bad_rows"] += 1
        self.data_t = max((str(m["t"]) for m in arr if isinstance(m, dict) and _hms_sec(m.get("t")) is not None), default=self.data_t)
        return {"ts": ts, "chunk": i, "out": out, "times": times_line(ts, self.data_t, nxt)}

    def pump(self):
        """收回已經抓到的、送出該問的；不會等待。回傳這次抓到的每一批。"""
        now, got = self.now_fn().timestamp(), []
        if not self.due:
            self.start = now
            self.due = {i: now + i * self.every / len(self.chunks) for i in range(len(self.chunks))}
        for fut in [f for f in self.busy if f.done()]:
            r = self._done(self.busy.pop(fut), fut, now)
            if r:
                got.append(r)
        if now >= self.next_at and len(self.busy) < self.width:
            going = set(self.busy.values())
            at = {i: max(t, self.retry.get(i, 0)) for i, t in self.due.items() if i not in going}
            i = min(at, key=at.get, default=None)            # 排最久的先問；剛失敗的排到後面，一直失敗的那批才不會卡住其他批
            if i is not None and at[i] <= now:
                self.next_at = now + self.SPACING * min(4, 1 + self.streak // 6)
                self.scan["asked"] += 1
                self.busy[self.pool.submit(self._ask, self.chunks[i])] = i
        return got

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)


def hms(ts):
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M:%S")


def times_line(last, data_t, nxt):
    return f"🕐 最後掃描 {hms(last)}｜資料更新 {data_t or '—'}｜下次掃描 {hms(nxt)}"


class StatusCard:
    """「監控啟動」那則訊息每分鐘改一次內容，顯示最後掃描、資料更新、下次掃描時間。改內容不會跳通知，一天還是只有這一則。"""
    EVERY, MAX_NEW = 60, 3   # 幾秒改一次；訊息被刪掉時一天最多重發幾次

    def __init__(self, mon, scanner, stats, head, day):
        self.mon, self.sc, self.stats, self.head, self.next = mon, scanner, stats, head, 0.0
        if (getattr(mon, "dc_status", None) or {}).get("date") != day:
            mon.dc_status = {"date": day, "id": None, "new": 0}

    def text(self, now, closed=False):
        ok, L = self.sc.ok if self.sc else {}, []
        if ok:
            last = max(ok.values())
            old = now - (min(ok.values()) if len(ok) == len(self.sc.chunks) else self.sc.start)
            slow = sum(len(c) for i, c in enumerate(self.sc.chunks) if now - ok.get(i, self.sc.start) > 150)
            L = [f"最後掃描 **{hms(last)}**（<t:{int(last)}:R>）", f"資料更新 **{self.sc.data_t or '—'}**",
                 "下次掃描 " + ("**已收盤**" if closed else f"**{hms(max(now, min(self.sc.due.values())))}**")]
            if not closed:
                L.append(f"⚠️ {slow} 檔超過 150 秒沒更新，這些股票的大單訊號會漏" if slow else f"全部 {sum(map(len, self.sc.chunks))} 檔都在 {round(old)} 秒內更新過")
        return "\n".join(L + ([""] if L else []) + [self.head])

    def push(self, now, closed=False):
        """回傳有沒有這則訊息可用；沒設定 webhook 或被篩選關掉就回 False，由原本的推播方式處理。"""
        self.next = now + self.EVERY
        cat, label, url = output.dc_route("report")
        st = self.mon.dc_status
        if not url or not nf.allow(nf.load_filter(), "system"):
            return False
        text = output.dc_tag(self.text(now, closed), cat, url=url)
        try:
            new = not st["id"]
            if new and st["new"] >= self.MAX_NEW:
                return False
            st["id"] = output.upsert_message(text, url, label, st["id"])
            if new:
                st["new"] += 1
                self.stats["sent"] += 1
            return True
        except Exception as ex:  # noqa: BLE001  顯示用的，失敗不影響監控
            if getattr(ex, "code", None) == 404:
                st["id"] = None                              # 訊息被刪了：下次重發一則
            self.stats["last_dc_error"] = redact(repr(ex))[:200]
            return False


def scan_summary(scan):
    """掃描統計，寫進偵錯報告。股票有沒有真的更新看「每檔更新間隔」；隔超過 150 秒的樣本訊號不採用。"""
    out = {"提問次數": scan["asked"], "成功次數": scan["ok"], "被拒絕次數": scan["refused"], "略過筆數": scan["bad_rows"]}
    if scan["asked"]:
        out["單次成功率%"] = round(scan["ok"] / scan["asked"] * 100)
    u = sorted(b - a for t in scan["seen"].values() for a, b in zip(t, t[1:]))
    if u:
        out.update({"每檔更新間隔中位數秒": round(u[len(u) // 2]), "每檔更新九成內秒": round(u[int(len(u) * 0.9)]), "每檔更新最長秒": round(u[-1]),
                    "每檔更新超過75秒%": round(sum(x > 75 for x in u) / len(u) * 100), "每檔更新超過150秒%": round(sum(x > 150 for x in u) / len(u) * 100)})
    g = sorted(scan["lag"])
    if g:
        out.update({"抓到資料到推播中位數秒": round(g[len(g) // 2], 1), "抓到資料到推播最長秒": round(g[-1], 1)})
    return out


def write_report(run, stats):
    run.steps = [s for s in run.steps if s.name != "heartbeat"]  # 只留最新一筆，報告不會越長越長
    with run.step("heartbeat") as st:
        for k, v in stats.items():
            st.info(k, v)
    run.write()


def finish(run, stats):
    run.steps = [s for s in run.steps if s.name != "heartbeat"]
    with run.step("summary") as st:
        for k, v in stats.items():
            st.info(k, v)
        sc = stats.get("scan") or {}
        if sc.get("每檔更新間隔中位數秒", 0) > 90 or sc.get("每檔更新超過150秒%", 0) > 10:
            st.warn(f"全市場掃描太慢：每檔更新間隔中位數 {sc['每檔更新間隔中位數秒']} 秒、{sc['每檔更新超過150秒%']}% 超過 150 秒，大單打入／盤中選股／連買連賣訊號會漏", "MIS 變慢或被限速；看 mis 的失敗原因與回應秒數")
        if stats["dc_fail"]:
            st.warn(f"Discord 有 {stats['dc_fail']} 則送失敗：{stats['last_dc_error']}", "確認 DISCORD_WEBHOOK_URL 是否有效（webhook 被刪除會回 404）")
        if stats["fail"]:
            top = sorted((stats.get("fail_slots") or {}).items(), key=lambda kv: -kv[1])[:5]
            st.warn(f"MIS 輪詢失敗 {stats['fail']} 次，最後一次：{stats['last_error']}"
                    + (f"；集中時段：{'、'.join(f'{k}×{v}' for k, v in top)}" if top else ""),
                    "偶發可忽略；一直失敗看 mis_probe 步驟")
    run.write()
    print(f"\n=== live: {run.summary()} ===")
    return 1 if run.failed_critical() else 0
