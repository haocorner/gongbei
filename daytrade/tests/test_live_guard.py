"""2026-12-30：盤中監控中斷後自動接回，並說清楚中斷了多久。"""
import json
import os
import sys
import time
from datetime import datetime, timedelta

import live_guard as G
import selfcheck as S
from dt import live
from dt.debug import TZ


def at(h, m, s=0): return datetime(2026, 12, 31, h, m, s, tzinfo=TZ)


class Proc:
    """假的監控程式：plan 是（活幾秒、結束碼、會不會更新 alive）。"""
    def __init__(self, clock, plan, alive):
        self.clock, (self.life, self.rc, self.beats), self.alive = clock, plan, alive
        self.born, self.returncode = clock[0], None

    def poll(self):
        if self.beats:
            open(self.alive, "w").close()
            os.utime(self.alive, (self.clock[0].timestamp(),) * 2)
        if self.returncode is None and (self.clock[0] - self.born).total_seconds() >= self.life:
            self.returncode = self.rc
        return self.returncode

    def kill(self): self.returncode = -9
    def wait(self): pass


def run(tmp_path, start, plans):
    clock, born, alive = [start], [], str(tmp_path / "alive")

    def popen(cmd, env):
        born.append((clock[0], env["LIVE_RESTART"]))
        return Proc(clock, plans[min(len(born), len(plans)) - 1], alive)

    def sleep(s): clock[0] += timedelta(seconds=s)
    return G.guard(["x"], alive, now=lambda: clock[0], sleep=sleep, popen=popen), born


def test_crash_is_restarted_and_normal_end_is_not(tmp_path):
    rc, born = run(tmp_path, at(10, 0), [(600, 1, True), (600, 0, True)])
    assert rc == 0 and [n for _, n in born] == ["0", "1"]
    assert (born[1][0] - born[0][0]).total_seconds() <= 600 + 5 + G.WAIT


def test_stalled_monitor_is_killed_but_waiting_for_open_is_fine(tmp_path):
    rc, born = run(tmp_path, at(10, 0), [(9999, 0, False), (60, 0, True)])
    assert rc == 0 and len(born) == 2 and (born[1][0] - born[0][0]).total_seconds() < G.STALL + 60
    rc, born = run(tmp_path, at(8, 0), [(3000, 0, False)])         # 08:00～08:50 等開盤，沒有動靜是正常的
    assert rc == 0 and len(born) == 1


def test_restart_is_limited_and_stops_near_close(tmp_path):
    rc, born = run(tmp_path, at(10, 0), [(30, 1, True)])
    assert rc == 1 and len(born) == G.MAX_RESTART + 1
    rc, born = run(tmp_path, at(13, 21), [(30, 1, True)])
    assert rc == 1 and len(born) == 1


def test_guard_with_a_real_process(tmp_path):
    mark = tmp_path / "ran"
    code = f"import os,sys;p={str(mark)!r};n=os.path.exists(p);open(p,'a').write('x');sys.exit(0 if n else 3)"
    assert G.guard([sys.executable, "-c", code], str(tmp_path / "a"), now=lambda: at(10, 0), sleep=lambda s: time.sleep(0.05)) == 0
    assert mark.read_text() == "xx"


def test_resume_dispatches_then_gives_up_with_a_notice():
    did = []
    r = lambda n, c="failure", st="completed": [{"id": i, "status": st, "conclusion": c, "created": at(9, i)} for i in range(n)]
    go = lambda t, runs: G.resume({}, t, runs, lambda: did.append("d"), did.append, me=99)
    assert go(at(10, 0), r(1)) == "dispatch" and go(at(10, 0), r(9, "cancelled")) == "dispatch"
    assert go(at(10, 0), r(1) + [{"id": 99, "status": "in_progress", "conclusion": None, "created": at(9, 30)}]) == "dispatch"   # 自己還沒結束不算排隊
    assert go(at(10, 0), r(1, None, "pending")) == "queued" and did == ["d"] * 3
    assert go(at(13, 21), r(1)) is None and G.resume({"skip_dates": ["2026-12-31"]}, at(10, 0), r(1), None, None) is None
    assert go(at(10, 0), r(G.MAX_FAIL - 1)) == "notify" and "不再自動重啟" in did[-1]


def test_gap_text(tmp_path, monkeypatch):
    p = tmp_path / "e.json"
    monkeypatch.setattr(live, "EVENTS_PATH", str(p))
    day, opening = "2026-12-31", at(9, 0)
    assert live.gap_text(day, at(10, 0), opening) is None                                  # 今天第一次啟動
    p.write_text(json.dumps({"date": day, "index": {"ts": "10:12:00"}}))
    t = live.gap_text(day, at(10, 16), opening)
    assert "10:12～10:16 中斷約 4 分鐘" in t and live.gap_text(day, at(10, 13), opening) is None
    p.write_text(json.dumps({"date": day, "index": {"ts": "08:50:00"}}))
    assert "09:00～09:05" in live.gap_text(day, at(9, 5), opening) and live.gap_text(day, at(8, 55), opening) is None
    p.write_text(json.dumps({"date": "2026-12-30", "index": {"ts": "10:12:00"}}))
    assert live.gap_text(day, at(10, 16), opening) is None                                 # 昨天的檔案不算


def test_gap_notice_goes_to_the_report_channel_and_workflow_uses_the_guard():
    from dt import output
    assert output.dc_category(text="⚠️ 即時監控：10:12～10:16 中斷約 4 分鐘，已自動接回。大單、停損和到價") == "report"
    y = open(os.path.join(S.HERE, "..", ".github", "workflows", "live.yml"), encoding="utf-8").read()
    assert "live_guard.py &" in y and "live_guard.py --resume" in y and "!cancelled()" in y
