"""四項調整（2026-12-31 使用者拍板）：停推兩種大單、盤勢合成一個、停三個影子紀錄、首頁九策略入口。"""
import json
import re
from pathlib import Path

from dt import live, notify_filter as nf, research

ROOT = Path(__file__).resolve().parents[2]
JS = (ROOT / "docs" / "app.js").read_text(encoding="utf-8")


def fn(name):
    return re.search(r"^function %s\([\s\S]*?^\}$" % name, JS, re.M).group(0)


# ---------- 1 停推 ----------
def test_big_order_pushes_are_off_everywhere():
    a, b = (json.loads((ROOT / p / "notify_filter.json").read_text(encoding="utf-8")) for p in ("daytrade", "docs/data"))
    assert a == b and a["events"]["flow"] is False and a["events"]["streak"] is False
    assert a["events"]["pick_long"] is True and a["events"]["rb_support"] is True and a["events"]["candidate_entry"] is True   # 其他照推
    assert nf.DEFAULT["events"]["flow"] is False and nf.DEFAULT["events"]["streak"] is False


def test_muted_events_do_not_reach_discord(monkeypatch):
    sent = []
    monkeypatch.setattr(live, "_NFILT", nf._merge({}))
    monkeypatch.setattr(live.output, "post_discord", lambda *a, **k: sent.append(a))
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://discord.com/api/webhooks/1/x")
    st = {"sent": 0, "dc_fail": 0, "dc_skipped": 0}
    assert live.dc_send("💥 大單打入", st, event="flow") is False
    assert live.dc_send("🔥 大單連買", st, event="streak") is False
    assert not sent and st["filtered"] == 2


def test_start_message_says_record_only():
    assert live.scan_note(nf._merge({})) == "；全市場約每分鐘掃一次，大單打入、連買連賣只記錄不推播"
    assert live.scan_note(nf._merge({"events": {"flow": True, "streak": True}})) == "；全市場約每分鐘掃一次，推大單打入、連買連賣"


def test_saved_browser_setting_is_migrated_once():
    f = fn("drawNotifyFilter")
    assert "!cur.v1231" in f and "cur.events.flow = cur.events.streak = false" in f


# ---------- 2 盤勢合成一個 ----------
def test_only_one_market_verdict_on_home():
    assert "PICKS.light" not in fn("renderPicks") and "lightBox" not in JS
    assert "lightTip(PICKS.light)" in fn("renderOutlook")
    assert "L.label" not in fn("lightTip") and "L.score" not in fn("lightTip")   # 不再給第二個多空結論


# ---------- 3 停三個影子 ----------
def test_stopped_shadows_keep_their_last_numbers(tmp_path):
    out = research.build(minutes_dir=str(tmp_path))
    assert not {"orb", "vwapPullback", "rebound"} & set(out)
    got = {x["name"]: x["groups"] for x in out["stopped"]["items"]}
    assert got["ORB 回測進場"][0][1] == {"n": 1226, "avgPct": -0.34, "winRate": 36}
    assert got["VWAP 回踩（全市場取樣）"][0][1] == {"n": 2391, "avgPct": -0.31, "winRate": 37}
    assert all(g[1]["n"] == 0 for g in got["跌深反彈短打 A/B/C"])
    assert {"fibPullback", "rsStrong", "etfPassive", "squeeze", "dayTypes"} <= set(out)   # 其他研究照跑
    assert "rs.stopped" in fn("shadowPage")


def test_shadow_agg_pf():
    agg = research._rb_agg([3.0, -1.0, 2.0, -1.0])
    assert agg["n"] == 4 and agg["pf"] == 2.5 and agg["payoff"] == 2.5


# ---------- 4 九策略入口 ----------
def test_home_links_to_strategies():
    f = fn("renderPicks")
    assert 'href: "strategies.html"' in f and "只記錄・不推播" in f and (ROOT / "docs" / "strategies.html").exists()


def test_intra_list_waits_for_stocks():
    f = fn("intraBox")
    assert f.index("股票清單載入中") < f.index("var ev = {}")
