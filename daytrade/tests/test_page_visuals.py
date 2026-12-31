"""頁面圖示化（2026-12-31）：警語要看得到，掛單清單不能混進沒有價格的紀錄。"""
import re
from pathlib import Path

DOCS = Path(__file__).resolve().parents[2] / "docs"
JS = (DOCS / "app.js").read_text(encoding="utf-8")
CSS = (DOCS / "index.html").read_text(encoding="utf-8")
STRAT = (DOCS / "strategies.html").read_text(encoding="utf-8")


def test_observe_only_tags_stay_visible():
    for t in ("只觀察・不推播", "還沒證明有優勢", "不影響選股・推播・計分"):
        assert t in JS, t
    assert "只記錄，不影響候選與通知" in STRAT and "不是買賣建議" in STRAT


def test_missing_prices_say_so():
    # 價位尺缺資料時要寫資料不足，不能畫成 0
    assert "價位資料不足" in JS and "價位資料不足" in STRAT
    assert ".ps.none" in CSS and ".ps.none" in STRAT


def test_every_new_class_has_style():
    for c in ("vts", "vt", "vc", "ps", "psb", "pxc", "wr", "pg"):
        assert re.search(r"\.%s[{.> :,]" % c, CSS), c


def test_wall_list_needs_price_and_size():
    # 只記錄用的事件沒有價格與張數，以前會顯示成「委賣 — 張 @undefined」
    assert re.search(r"\.size.{0,40}\.price|\.price.{0,40}\.size", JS)
