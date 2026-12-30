"""盤中監控的看門程式（2026-12-30）：監控中途當掉或卡住，馬上重新啟動；整台機器壞掉則由 live.yml 的 resume 工作重新觸發。

- 不加參數：執行 run.py live 並看著它。異常結束、或超過 STALL 秒沒有動靜就重啟，一天最多 MAX_RESTART 次。
- --resume：live 工作沒有正常結束時，再觸發一次盤中監控（已經有別的在排隊就讓它接手）；一天壞掉 MAX_FAIL 次以後不再觸發，改推 Discord。
監控重啟後會從 live_events.json 接回已發過的通知，並推一則中斷了多久（dt/live.py 的 gap_text）。只用標準函式庫，不用 AI。
"""
import os
import subprocess
import sys
import time
from datetime import datetime

import selfcheck as S

STALL, MAX_RESTART, WAIT, MAX_FAIL = 300, 5, 15, 3
LAST = "13:20"      # 之後不再重啟：live.yml 13:25 後啟動也會跳過


def now():
    return datetime.now(S.TZ)


def guard(cmd, alive, now=now, sleep=time.sleep, popen=subprocess.Popen):
    """alive：監控每轉一圈就更新的檔案。回傳最後的結束碼（0＝正常收盤）。"""
    n = 0
    while True:
        born = now()
        p = popen(cmd, env={**os.environ, "LIVE_ALIVE": alive, "LIVE_RESTART": str(n)})
        while p.poll() is None:
            sleep(5)
            t = os.path.getmtime(alive) if os.path.exists(alive) else 0
            if (now() - born).total_seconds() > STALL and now().timestamp() - t > STALL and _market(now()):
                print(f"::warning::盤中監控 {STALL} 秒沒有動靜，重新啟動", flush=True)
                p.kill()
                p.wait()
        rc = p.returncode
        if not rc or n >= MAX_RESTART or now().strftime("%H:%M") >= LAST:
            return rc
        n += 1
        print(f"::warning::盤中監控異常結束（{rc}），第 {n} 次重新啟動", flush=True)
        sleep(WAIT * n)


def _market(t):
    return "09:01" <= t.strftime("%H:%M") < "13:35"


def resume(cfg, t, runs, dispatch, notify, me=None):
    """live 工作壞掉之後要做什麼：'dispatch'、'queued'（排隊中的會接手）、'notify' 或 None。me：現在這個 run，還沒結束，要另外算。"""
    day = t.strftime("%Y-%m-%d")
    if not S.is_trading_day(day, cfg) or t.strftime("%H:%M") >= LAST:
        return None
    others = [r for r in S._since(runs, S.at(day, "00:00")) if str(r["id"]) != str(me)]
    if any(r["status"] in S.OK_RUNNING for r in others):
        return "queued"
    bad = 1 + sum(r["conclusion"] not in ("success", "cancelled", "skipped") for r in others)
    if bad < MAX_FAIL:
        dispatch()
        return "dispatch"
    notify(f"⚠️ 即時監控：今天已經中斷 {bad} 次，不再自動重啟。盤中訊號、停損和到價提醒都停了，請看盤，或到 GitHub 手動啟動 Daytrade Live。")
    return "notify"


def main(argv):
    if "--resume" not in argv:
        return guard([sys.executable, "-u", "run.py", "live"], os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "live_alive"))
    from dt import output
    repo, token, t = os.environ["GITHUB_REPOSITORY"], os.environ["GH_TOKEN"], now()
    cfg = S.load_json(os.path.join(S.HERE, "config.json")) or {}

    def notify(text):
        cat, label, url = output.dc_route(text=text)
        if url:
            output.post_discord(output.dc_tag(text, cat, url=url), username=label, url=url, category=cat)
    runs = S.fetch_runs(repo, token, S.at(t.strftime("%Y-%m-%d"), "00:00")).get("live.yml", [])
    print("resume:", resume(cfg, t, runs, lambda: S.dispatch(repo, token, "live.yml"), notify, os.environ.get("GITHUB_RUN_ID")))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
