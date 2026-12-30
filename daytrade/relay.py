"""排程接力（2026-12-30）：GitHub 的定時排程會晚到，12/29 晚上晚了 7～8 小時，12/30 早上 06:05 的選股和 08:05 的盤中監控到 08:23 都還沒跑。
每一段工作結束時（以及夜盤監控跑的時候每 10 分鐘）呼叫這支，看現在該跑的有沒有跑，沒有就直接觸發；原本的定時排程照留當備援。

該跑的：盤後更新 16:40／17:10／21:40 → 夜盤監控（一段接一段到 05:00）→ 早上更新與推播 06:05 → 盤中監控。
收盤後的暫定更新由盤中監控自己觸發（live.yml）。只看交易日；同一段最多觸發兩次，避免一直失敗一直重跑。只用標準函式庫。
"""
import argparse
import os
import sys
import time
from datetime import datetime, timedelta

import selfcheck as S

CRON = {"40 5 * * 1-5": "afternoon", "40 8 * * 1-5": "evening", "10 9 * * 1-5": "evening", "40 13 * * 1-5": "evening",
        "5 22 * * 1-5": "morning", "5 22 * * 0": "morning", "35 23 * * 0-4": "screen"}
SLOT = {"40 5 * * 1-5": "13:25", "40 8 * * 1-5": "16:40", "10 9 * * 1-5": "17:10", "40 13 * * 1-5": "21:40", "5 22 * * 1-5": "06:05", "5 22 * * 0": "06:05"}
EVENING = ("16:40", "17:10", "21:40")
MAX_TRY = 2


def kind(run):
    """dt.yml 這個 run 在跑什麼（run-name 帶的指令或排程）；看不出來回空字串。"""
    x = (run.get("title") or "").removeprefix("Daytrade").strip()
    return CRON.get(x) or x.split("-")[0]


def _need(runs):
    """這一段還要不要觸發：沒有在跑、沒有成功，而且還沒試滿次數。"""
    return not any(S._good(r) for r in runs) and len(runs) < MAX_TRY


def done(schedule, now, runs, me=None):
    """定時排程晚到時：同一段已經有別的 run 做完或正在跑，就不用再跑一次（少打擾資料來源）。"""
    if schedule not in SLOT:
        return False
    start = S.at(now.strftime("%Y-%m-%d"), SLOT[schedule])
    start = start if start <= now else start - timedelta(days=1)
    return any(kind(r) == CRON[schedule] and str(r["id"]) != str(me) and (r["conclusion"] == "success" or r["status"] == "in_progress")
               for r in S._since(runs.get("dt.yml", []), start))


def due(now, cfg, state, runs, me=None):
    """現在該觸發的 [(workflow, inputs, 說明)]。me：正在收尾的這個 run；它做的那一段算做過，但不算「還在跑」。"""
    today, out = now.strftime("%Y-%m-%d"), []
    dt, live, night = (runs.get(k, []) for k in ("dt.yml", "live.yml", "night.yml"))
    running = lambda rs: any(r["status"] in S.OK_RUNNING and str(r["id"]) != str(me) for r in rs)
    base = today if now.hour >= 5 else (now - timedelta(days=1)).strftime("%Y-%m-%d")   # 凌晨算前一天的盤後與夜盤
    early = S.at(today, "05:05")
    if S.is_trading_day(base, cfg):
        slot = next((t for t in reversed(EVENING) if now >= S.at(base, t)), None)
        if slot and _need([r for r in S._since(dt, S.at(base, slot)) if kind(r) == "evening"]):
            out.append(("dt.yml", {"command": "evening-quiet"}, f"{slot} 盤後更新"))
        if now >= S.at(base, "13:40") and (now.hour >= 5 or now < S.at(today, "04:30")):
            tried = [r for r in S._since(night, now - timedelta(hours=1)) if r["status"] == "completed"]
            if not running(night) and len(tried) < MAX_TRY:
                out.append(("night.yml", None, "夜盤監控"))
    if S.at(today, "06:05") <= now < S.at(today, "09:00"):
        busy = running(dt)
        ran = [r for r in S._since(dt, early) if kind(r) == "morning"]
        if S.is_trading_day(today, cfg):
            if (state.get("notified") or {}).get("date") != today and not busy and len(ran) < MAX_TRY:
                out.append(("dt.yml", {"command": "morning"}, "早上更新與推播"))
        elif S.is_trading_day((now - timedelta(days=1)).strftime("%Y-%m-%d"), cfg) and not busy and _need(ran):
            out.append(("dt.yml", {"command": "morning"}, "夜盤收盤後更新網站"))
    if S.is_trading_day(today, cfg) and early <= now < S.at(today, "13:00"):
        ready = (state.get("notified") or {}).get("date") == today or now >= S.at(today, "08:20")   # 早上更新還沒好就先等，才不會監控到前一晚的名單
        if ready and _need(S._since(live, S.at(today, "00:00"))):
            out.append(("live.yml", None, "盤中監控"))
    return out


def once(cfg, dry=False, busy=False):
    now = datetime.now(S.TZ)
    repo, token = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GH_TOKEN", "")
    state = {"notified": S.load_json(os.path.join(S.DATA, "notified.json"))}
    jobs = due(now, cfg, state, S.fetch_runs(repo, token, now - timedelta(hours=30)), None if busy else os.environ.get("GITHUB_RUN_ID"))
    for wf, inputs, label in jobs:
        if not dry:
            S.dispatch(repo, token, wf, inputs)
        print(f"{now:%m/%d %H:%M} {'（試跑）' if dry else ''}已觸發：{label}", flush=True)
    if not jobs:
        print(f"{now:%m/%d %H:%M} 不用觸發", flush=True)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--busy", action="store_true", help="自己還會繼續跑（夜盤監控途中呼叫）")
    p.add_argument("--done", metavar="CRON", help="這個定時排程的工作已經有人做了就印 1")
    a = p.parse_args(argv)
    if a.done is not None:
        try:
            now = datetime.now(S.TZ)
            runs = S.fetch_runs(os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GH_TOKEN", ""), now - timedelta(hours=30))
            print(int(done(a.done, now, runs, os.environ.get("GITHUB_RUN_ID"))))
        except Exception:  # noqa: BLE001  查不到就照跑
            print(0)
        return 0
    cfg = S.load_json(os.path.join(S.HERE, "config.json")) or {}
    for i in range(3):
        try:
            once(cfg, a.dry_run, a.busy)
            return 0
        except Exception as ex:  # noqa: BLE001  接力失敗不能拖垮原本的工作
            print(f"::warning::排程接力第 {i + 1} 次失敗：{str(ex)[:150]}", flush=True)
            time.sleep(5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
