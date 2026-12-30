"""2026-12-30 報告拆三類（盤前摘要提醒/盤後檢討追蹤/檢視績效-追蹤影子）移入口。

正例＋近失例：報告內文提到大單/隔日沖/反彈不誤進交易頻道；
隔日沖名單的「盤後定價交易」不被裸「盤後」誤判成盤後檢討。
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
import discord_rename as dr  # noqa: E402
from dt import output  # noqa: E402

CASES = [
    ("【盤前檢查】今日候選 8 檔，大單與隔日沖名單見網站", "report"),
    ("【盤中摘要】指數 +1%，大單連買 3 檔", "report"),
    ("📡 即時監控啟動：大額成交與委買賣大單", "report"),
    ("【盤後檢查】快照已產出，隔日沖結算完成", "report_post"),
    ("【盤後檢討追蹤】候選對照收盤，反彈訊號檢討", "report_post"),
    ("【週檢討】影子策略 PF 更新", "report_perf"),
    ("【追蹤影子】跌深反彈 A/B/C 累積 n=5", "report_perf"),
    ("【反彈追蹤】第 8/20 日，平均超額 -0.54pp", "report_perf"),
    ("🌙 隔日沖名單：下單 14:00～14:30 盤後定價交易", "overnight"),
    ("💥 大單打入（盤中選股提示）", "big"),
    ("📈 盤中反彈訊號（初步反彈）", "rebound"),
]


def _chan(cid, name, typ=0, parent=None, pos=0):
    return {"id": cid, "name": name, "type": typ,
            "parent_id": parent, "position": pos}


class ReportSplitTest(unittest.TestCase):
    def test_report_categories_first(self):
        for text, cat in CASES:
            with self.subTest(text=text):
                self.assertEqual(output.dc_category(text=text), cat)

    def test_report_fallback_envs(self):
        self.assertEqual(output.DC_CATEGORIES["report"][1][0],
                         "DISCORD_WEBHOOK_REPORT")
        self.assertEqual(output.DC_CATEGORIES["report_post"][1],
                         ("DISCORD_WEBHOOK_REPORT_POST",
                          "DISCORD_WEBHOOK_REPORT", "DISCORD_WEBHOOK_URL"))
        self.assertEqual(output.DC_CATEGORIES["report_perf"][1][0],
                         "DISCORD_WEBHOOK_REPORT_PERF")

    def test_plan_renames_old_report_and_creates_missing(self):
        renames, creates = dr.plan(
            [_chan("1", "📋-盤前盤後", parent="trade", pos=4)])
        self.assertEqual([(c["id"], t) for c, t in renames],
                         [("1", "📋-盤前摘要提醒")])
        self.assertEqual(creates,
                         ["📝-盤後檢討追蹤", "📊-檢視績效-追蹤影子"])

    def test_plan_layout_moves_report_to_entry_after_panels(self):
        chans = [
            _chan("entry", dr.ENTRY_CATEGORY, typ=4, pos=0),
            _chan("a", "📢-公告", typ=5, parent="entry", pos=0),
            _chan("s", "💌-客服專區", parent="entry", pos=1),
            _chan("ai", "👩‍💼-ai客服助理", parent="entry", pos=2),
            _chan("trade", "交易", typ=4, pos=1),
            _chan("d", "⚡-當沖", parent="trade", pos=0),
            _chan("b", "💥-大單訊號", parent="trade", pos=1),
            _chan("r", "📈-反彈訊號", parent="trade", pos=2),
            _chan("o", "🌙-隔日沖", parent="trade", pos=3),
            _chan("pre", "📋-盤前摘要提醒", parent="trade", pos=4),
            _chan("post", "📝-盤後檢討追蹤", parent="trade", pos=5),
            _chan("perf", "📊-檢視績效-追蹤影子", parent="trade", pos=6),
            _chan("star", "⭐-我的追蹤", parent="watch", pos=0),
            _chan("keno", "彩球通知", parent="keno", pos=0),
        ]
        moves, deletes, _notes = dr.plan_layout(chans)
        self.assertEqual({(c["id"], p, pos) for c, p, pos in moves},
                         {("pre", "entry", 3), ("post", "entry", 4),
                          ("perf", "entry", 5)})
        self.assertEqual(deletes, [])

    def test_plan_layout_idempotent_when_done(self):
        chans = [
            _chan("entry", dr.ENTRY_CATEGORY, typ=4, pos=0),
            _chan("a", "📢-公告", typ=5, parent="entry", pos=0),
            _chan("s", "💌-客服專區", parent="entry", pos=1),
            _chan("ai", "👩‍💼-ai客服助理", parent="entry", pos=2),
            _chan("pre", "📋-盤前摘要提醒", parent="entry", pos=3),
            _chan("post", "📝-盤後檢討追蹤", parent="entry", pos=4),
            _chan("perf", "📊-檢視績效-追蹤影子", parent="entry", pos=5),
            _chan("trade", "交易", typ=4, pos=1),
            _chan("d", "⚡-當沖", parent="trade", pos=0),
            _chan("b", "💥-大單訊號", parent="trade", pos=1),
            _chan("r", "📈-反彈訊號", parent="trade", pos=2),
            _chan("o", "🌙-隔日沖", parent="trade", pos=3),
        ]
        moves, deletes, _notes = dr.plan_layout(chans)
        self.assertEqual(moves, [])
        self.assertEqual(deletes, [])


if __name__ == "__main__":
    unittest.main()
