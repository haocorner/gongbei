"""海龜三件套（2027-01-02）：ATR sizing 配對／族群封頂標示／回撤降倉，只記錄。"""
import unittest

from dt import paper, turtle

BUCKETS = paper.BUCKETS


def _trade(date="2027-01-04", code="2330", kind="做多候選", net=1000, pct=2.0,
           shares=500, entry=100.0):
    return {"date": date, "code": code, "kind": kind, "net": net, "pct": pct,
            "shares": shares, "entry": entry}


def _build(trades, picks, curve=None):
    curve = curve or [{"date": t["date"], "cap": 1_000_000} for t in trades]
    return turtle.build(trades, picks, curve, BUCKETS, paper.bucket_of, 1_000_000)


class TestTurtle(unittest.TestCase):
    def test_b_shares_risk_equalized_and_capped(self):
        # 1% × 100萬 ÷ (2×5) = 1000 股；分倉上限 15% → 1500 股封頂不 binding
        self.assertEqual(turtle.b_shares(1_000_000, 5, 100, 150_000), 1000)
        # ATR 小 → 股數大，但曝險封頂 15 萬 / 100 = 1500
        self.assertEqual(turtle.b_shares(1_000_000, 1, 100, 150_000), 1500)
        self.assertEqual(turtle.b_shares(1_000_000, None, 100, 150_000), 0)
        self.assertEqual(turtle.b_shares(1_000_000, 5, None, 150_000), 0)

    def test_missing_atr_not_in_b_account(self):
        trades = [_trade(code="2330"), _trade(code="2317")]
        picks = {"2027-01-04": {"2330": {"atr14": 5, "sector": "半導體"}}}
        r = _build(trades, picks)
        self.assertEqual(r["pairN"], 1)
        self.assertEqual(r["missingAtr"], 1)
        self.assertEqual(r["a"]["n"], 1)
        self.assertEqual(r["b"]["n"], 1)

    def test_sector_over_limit_flagged_not_blocked(self):
        # 同族群兩筆各 20 萬曝險（2000股×100）合計 40% > 25% 上限
        trades = [_trade(code="2330", shares=2000), _trade(code="2454", shares=2000)]
        picks = {"2027-01-04": {"2330": {"atr14": 5, "sector": "半導體"},
                                "2454": {"atr14": 5, "sector": "半導體"}}}
        r = _build(trades, picks)
        self.assertEqual(r["sectorOver"]["groups"], 1)
        self.assertEqual(r["sectorOver"]["n"], 2)
        self.assertEqual(r["pairN"], 2)   # 超限只標示，配對照常進帳不擋
        # 近失例：合計剛好 25% 不算超限
        trades2 = [_trade(code="2330", shares=1250), _trade(code="2454", shares=1250)]
        r2 = _build(trades2, picks)
        self.assertEqual(r2["sectorOver"]["groups"], 0)

    def test_sector_unknown_not_grouped(self):
        r = _build([_trade(code="9999", shares=9000)], {})
        self.assertEqual(r["sectorUnknown"], 1)
        self.assertEqual(r["sectorOver"]["groups"], 0)

    def test_dd_factor_steps_and_near_miss(self):
        self.assertEqual(turtle.dd_factor(4.99), 1.0)
        self.assertEqual(turtle.dd_factor(5.0), 0.8)
        self.assertEqual(turtle.dd_factor(9.99), 0.8)
        self.assertEqual(turtle.dd_factor(10.0), 0.64)

    def test_dd_ladder_applies_to_b_only(self):
        # B 首日大虧造成回撤 ≥5%，次日單位縮 20%
        trades = [_trade(date="2027-01-04", pct=-50.0, net=-50000),
                  _trade(date="2027-01-05", pct=10.0, net=1000)]
        picks = {d: {"2330": {"atr14": 1, "sector": "半導體"}}
                 for d in ("2027-01-04", "2027-01-05")}
        r = _build(trades, picks)
        self.assertGreaterEqual(r["ddTriggers"], 1)
        self.assertGreaterEqual(r["ddDays"], 1)
        self.assertEqual(r["a"]["net"], -49000)   # A 帳不受降倉影響

    def test_ready_gate_needs_30_pairs(self):
        trades = [_trade(date=f"2027-01-{d:02d}") for d in range(4, 14)]
        picks = {t["date"]: {"2330": {"atr14": 5, "sector": "半導體"}} for t in trades}
        r = _build(trades, picks)
        self.assertEqual(r["pairN"], 10)
        self.assertFalse(r["ready"])


if __name__ == "__main__":
    unittest.main()
