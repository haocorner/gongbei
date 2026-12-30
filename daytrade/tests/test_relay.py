"""排程接力（2026-12-30）：該跑的沒跑才觸發、不重複、不會自己觸發自己跑個沒完。"""
import re
from datetime import datetime
from pathlib import Path

import relay as R
import selfcheck as S

CFG = {"skip_dates": ["2026-12-25", "2027-01-01"]}
WF = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def t(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=S.TZ)


def run(created, title="", status="completed", conclusion="success", rid=1):
    return {"id": rid, "event": "schedule", "status": status, "conclusion": conclusion if status == "completed" else None,
            "title": title, "created": t(created), "url": ""}


def due(now, notified=None, me=None, **runs):
    got = R.due(t(now), CFG, {"notified": {"date": notified}}, {k + ".yml": v for k, v in runs.items()}, me)
    return [(w, (i or {}).get("command")) for w, i, _ in got]


def test_1230_morning_would_have_started():
    """12/30 實際情況：05:05 夜盤結束、排程全都還沒到。"""
    late = [run("2026-12-30 04:56", "Daytrade 40 13 * * 1-5")]
    night = [run("2026-12-29 23:34", rid=9, status="in_progress")]
    assert due("2026-12-30 06:05", "2026-12-29", me=9, dt=late, night=night) == [("dt.yml", "morning")]
    # 早上更新推播完（07:00）→ 接著觸發盤中監控，只觸發一次
    dt = late + [run("2026-12-30 06:05", "Daytrade morning", status="in_progress", rid=5)]
    assert due("2026-12-30 07:01", "2026-12-30", me=5, dt=dt) == [("live.yml", None)]
    assert due("2026-12-30 07:02", "2026-12-30", dt=dt, live=[run("2026-12-30 07:01", status="queued")]) == []


def test_live_waits_for_todays_list_but_not_forever():
    dt = [run("2026-12-30 08:00", "Daytrade morning", status="in_progress")]
    assert due("2026-12-30 08:10", "2026-12-29", dt=dt) == []
    assert due("2026-12-30 08:20", "2026-12-29", dt=dt) == [("live.yml", None)]
    assert due("2026-12-30 13:05", "2026-12-30") == []


def test_evening_slots():
    assert due("2026-12-30 16:50", "2026-12-30", night=[run("2026-12-30 15:00", status="in_progress")]) == [("dt.yml", "evening-quiet")]
    # 自己就是這一段的盤後更新：做完不能再觸發自己
    me = [run("2026-12-30 16:50", "Daytrade evening-quiet", status="in_progress", rid=7)]
    assert due("2026-12-30 16:58", "2026-12-30", me=7, dt=me, night=[run("2026-12-30 15:00", status="in_progress")]) == []
    ok = [run("2026-12-30 16:50", "Daytrade evening-quiet")]
    N = [run("2026-12-30 21:00", status="in_progress")]
    assert due("2026-12-30 17:20", "2026-12-30", dt=ok, night=N) == [("dt.yml", "evening-quiet")]     # 17:10 那段還沒有
    # 13:40 的暫定更新晚到，不能當成盤後更新跑過了
    assert due("2026-12-30 21:58", "2026-12-30", dt=[run("2026-12-30 21:55", "Daytrade 40 5 * * 1-5")], night=N) == [("dt.yml", "evening-quiet")]
    # 過了午夜還是算前一天的；失敗最多補一次
    bad = run("2026-12-30 21:50", "Daytrade evening-quiet", conclusion="failure")
    assert due("2026-12-31 00:30", "2026-12-30", dt=[bad], night=N) == [("dt.yml", "evening-quiet")]
    assert due("2026-12-31 00:30", "2026-12-30", dt=[bad, bad], night=N) == []


def test_night_segments_chain():
    assert due("2026-12-30 13:46", "2026-12-30", me=3, dt=[run("2026-12-30 13:36", "Daytrade afternoon", status="in_progress", rid=3)]) == [("night.yml", None)]
    seg = [run("2026-12-30 15:00", status="in_progress", rid=4)]
    ev = [run("2026-12-30 21:40", "Daytrade evening-quiet")]
    assert due("2026-12-30 21:45", "2026-12-30", dt=ev, night=seg) == []                      # 途中呼叫：自己還在跑
    assert due("2026-12-30 21:45", "2026-12-30", me=4, dt=ev, night=seg) == [("night.yml", None)]   # 收尾：接下一段
    assert due("2026-12-31 04:40", "2026-12-30", me=4, dt=ev, night=seg) == []                # 快收盤了不再接
    quick = [run("2026-12-30 21:20", conclusion="failure"), run("2026-12-30 21:35", conclusion="failure")]
    assert due("2026-12-30 21:45", "2026-12-30", dt=ev, night=quick) == []                    # 一直失敗就停


def test_holidays_and_weekend():
    assert due("2027-01-01 08:30", "2026-12-31") == [("dt.yml", "morning")]                   # 元旦早上：夜盤收了，只更新網站
    assert due("2027-01-02 08:30", "2026-12-31") == []
    assert due("2027-01-01 16:50", "2026-12-31") == []
    assert due("2027-01-04 06:15", "2026-12-31") == [("dt.yml", "morning")]                   # 週一沒有夜盤可接


def test_late_cron_skips_only_when_same_part_is_done():
    ok = {"dt.yml": [run("2026-12-30 16:50", "Daytrade evening-quiet"), run("2026-12-31 00:45", "Daytrade 40 8 * * 1-5", status="in_progress", rid=8)]}
    assert R.done("40 8 * * 1-5", t("2026-12-31 00:45"), ok, me=8)
    assert not R.done("40 13 * * 1-5", t("2026-12-31 00:45"), ok, me=8)                       # 21:40 那段還沒有人跑（自己不算）
    assert not R.done("35 23 * * 0-4", t("2026-12-31 08:45"), ok)                             # 07:35 備援自己會看有沒有推播過


def test_workflow_crons_match():
    y = (WF / "dt.yml").read_text(encoding="utf-8")
    assert set(re.findall(r'- cron: "([^"]+)"', y)) == set(R.CRON)
    assert 'run-name: "Daytrade ${{ inputs.command || github.event.schedule }}"' in y
    for f in ("dt.yml", "night.yml", "relay.yml"):
        s = (WF / f).read_text(encoding="utf-8")
        assert "python relay.py" in s and "actions: write" in s


def test_selfcheck_late_run_checks_the_right_day(monkeypatch):
    """12/29 19:47 的自檢隔天 03:11 才跑，誤報 4 個問題。"""
    assert S.check_time("evening", t("2026-12-30 03:11")) == t("2026-12-29 23:59")
    assert S.check_time("evening", t("2026-12-29 21:58")) == t("2026-12-29 21:58")
    assert S.check_time("afternoon", t("2026-12-29 21:58")) == t("2026-12-29 21:58")
    assert S.check_time("evening", t("2026-12-30 07:00")) is None
    assert S.check_time("morning", t("2026-12-30 09:30")) == t("2026-12-30 09:30")
    assert S.check_time("morning", t("2026-12-30 14:30")) is None
