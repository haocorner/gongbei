"""優化配對（2027-01-02）：隔日沖降倉/封單濾網、選空嚴濾網、掃描分段、影子去重。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from dt import optimize as op  # noqa: E402


def on(date, code, ret, val, seal=80, side="long", fill=1.0):
    return {"date": date, "code": code, "side": side, "ret": ret, "val": val,
            "sealQ": seal, "fill": fill}


class OvernightPair(unittest.TestCase):
    def test_b_cap_smaller_than_a(self):
        evs = [on("2026-12-31", str(i), 1.0, 100 - i) for i in range(8)]
        r = op.overnight_pair(evs)
        self.assertEqual(r["a"]["n"], 5)   # 50萬/10萬
        self.assertEqual(r["b"]["n"], 2)   # 25萬/10萬
        self.assertGreater(r["a"]["net"], r["b"]["net"])

    def test_seal_filter_median_and_missing(self):
        evs = [on("2026-12-31", "1", 2.0, 90, seal=90),
               on("2026-12-31", "2", -2.0, 80, seal=10),
               on("2026-12-31", "3", 2.0, 70, seal=None)]
        r = op.overnight_pair(evs)
        self.assertEqual(r["sealMin"], 50.0)       # 中位 (90+10)/2
        self.assertEqual(r["c"]["n"], 1)           # 只剩 seal90；缺值不進
        self.assertEqual(r["a"]["n"], 3)

    def test_floor_and_fill(self):
        r = op.overnight_pair([on("2026-12-31", "1", -9.0, 1, fill=0.5)])
        self.assertEqual(r["a"]["net"], round(100_000 * 0.5 * -3.2 / 100))


class PickShortPair(unittest.TestCase):
    def ev(self, ratio, share, pct, ret=-1.0):
        return {"date": "2026-12-31", "code": "1", "ratio": ratio,
                "share": share, "pct": pct, "ret": ret}

    def test_strict_boundaries(self):
        self.assertTrue(op.pick_short_strict(self.ev(4.0, 75, -1.5)))
        self.assertFalse(op.pick_short_strict(self.ev(3.99, 75, -1.5)))   # 量比近失
        self.assertFalse(op.pick_short_strict(self.ev(4.0, 74, -1.5)))    # 賣比近失
        self.assertFalse(op.pick_short_strict(self.ev(4.0, 75, -1.49)))   # 跌幅近失
        self.assertFalse(op.pick_short_strict(self.ev(4.0, 75, -3.01)))   # 跌太深不追
        self.assertFalse(op.pick_short_strict({"ratio": None, "share": 90, "pct": -2}))

    def test_pair_counts(self):
        r = op.pick_short_pair([self.ev(5, 90, -2, ret=2.0), self.ev(3, 65, -1, ret=-2.0)])
        self.assertEqual((r["a"]["n"], r["b"]["n"]), (2, 1))
        self.assertGreater(r["b"]["pf"] or 99, r["a"]["pf"])


class ScanSegment(unittest.TestCase):
    def test_segment_and_dedup(self):
        flow = {"2026-12-30": [{"type": "pick", "code": "1", "side": "long"}],
                "2026-12-31": [{"type": "pick", "code": "1", "side": "long"},
                               {"type": "pick", "code": "1", "side": "long"},
                               {"type": "flow", "code": "2", "side": "long"}]}
        r = op.scan_segment(flow)
        self.assertEqual(r["before"]["total"], 1)
        self.assertEqual(r["after"]["total"], 3)
        self.assertEqual(r["after"]["pickDup"], 1)   # 同日同股同向重複要抓到


class ShadowDedup(unittest.TestCase):
    def test_overlap(self):
        rb = {"2026-12-30": [{"code": "1"}, {"code": "2"}], "2026-12-31": [{"code": "9"}]}
        st = {"2026-12-30": [{"code": "2"}, {"code": "3"}], "2026-12-31": [{"code": "9"}]}
        flow = {"2026-12-31": [{"type": "pick", "code": "9"},
                               {"type": "flow", "code": "9"},
                               {"type": "pick", "code": "8"}]}
        r = op.shadow_dedup(rb, st, flow)
        self.assertEqual((r["overlapN"], r["dedupN"], r["overlapRate"]), (1, 3, 50))
        self.assertEqual(r["flowMultiN"], 1)


if __name__ == "__main__":
    unittest.main()
