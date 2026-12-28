"""題材資金排行影子版（2026-12-28）：占比流入排序、重疊不相加、資料不足回 None。"""
import unittest

from dt.themes import THEMES, theme_flow


def snap(date, quotes):
    return {"date": date, "quotes": quotes}


def q(close, prev, value, name="x"):
    return {"close": close, "prev_close": prev, "value": value, "name": name}


class ThemeFlowTest(unittest.TestCase):
    def test_thirty_themes(self):
        self.assertEqual(len(THEMES), 30)
        for codes in THEMES.values():
            self.assertGreaterEqual(len(codes), 3)

    def test_inflow_ranked_first(self):
        themes = {"熱": ["1111", "2222", "3333"], "冷": ["4444", "5555", "6666"]}
        snaps = []
        for i in range(21):
            hot = 1e8 if i < 20 else 9e8  # 今日熱題材成交值暴增
            snaps.append(snap(f"2026-12-{i+1:02d}", {
                "1111": q(110, 100, hot), "2222": q(55, 50, hot), "3333": q(22, 20, hot),
                "4444": q(90, 100, 1e8), "5555": q(45, 50, 1e8), "6666": q(18, 20, 1e8),
                "7777": q(10, 10, 1e9)}))
        out = theme_flow(snaps, themes)
        self.assertEqual(out["rows"][0]["s"], "熱")
        self.assertGreater(out["rows"][0]["d"], 0)
        self.assertLess(out["rows"][1]["d"], 0)
        self.assertEqual(out["rows"][0]["up"], 3)
        self.assertEqual(out["rows"][0]["streak"], 1)

    def test_overlap_share_uses_market_denominator(self):
        # 同一檔同時屬兩題材：各自占比以全市場為分母，不因重疊灌水
        themes = {"A": ["1111", "2222", "3333"], "B": ["1111", "4444", "5555"]}
        snaps = [snap(f"d{i}", {c: q(10, 10, 1e8) for c in
                                ["1111", "2222", "3333", "4444", "5555"]})
                 for i in range(21)]
        out = theme_flow(snaps, themes)
        for row in out["rows"]:
            self.assertAlmostEqual(row["share"], 60.0, places=1)
            self.assertAlmostEqual(row["d"], 0.0, places=1)

    def test_short_history_none(self):
        self.assertIsNone(theme_flow([snap("d1", {})] * 3))


if __name__ == "__main__":
    unittest.main()
