"""網頁修正（2026-12-31）：收盤後的昨高、凌晨的夜盤、舊報價，以及重複頁面整併後不能掉的東西。"""
import re
import subprocess
from pathlib import Path

JS = (Path(__file__).resolve().parents[2] / "docs" / "app.js").read_text(encoding="utf-8")


def fn(name):
    return re.search(r"^function %s\((?:.*\}(?:\s*//.*)?$|[\s\S]*?^\}$)" % name, JS, re.M).group(0)


def node(code):
    subprocess.run(["node", "-e", "const eq=(a,b)=>{if(JSON.stringify(a)!==JSON.stringify(b)){console.error(a,'!=',b);process.exit(1)}};\n" + code], check=True)


def test_yesterday_high_skips_today_bar():
    # 盤後更新後日 K 已含當天，「過昨高」要跟前一天比，不然收盤後永遠 0 檔
    node(fn("barsBefore") + """
    const p={dates:['2026-12-29','2026-12-30','2026-12-31']};
    eq(barsBefore(p,'2026-12-31'),2); eq(barsBefore(p,'2027-01-04'),3); eq(barsBefore({dates:[]},'2026-12-31'),0);""")


def test_night_futures_stay_live_after_midnight():
    node("let LIVE,NOW;const R=Date;Date=class extends R{constructor(...a){a.length?super(...a):super(NOW)}};\n" + fn("liveFresh") + "\n" + fn("indexFresh") + """
    const at=(now,date,sess)=>{NOW=now;LIVE={date,index:{fut:{sess}}};return indexFresh()};
    eq(at('2026-12-31T02:00:00+08:00','2026-12-30','night'),true);
    eq(at('2026-12-31T05:30:00+08:00','2026-12-30','night'),false);
    eq(at('2026-12-31T02:00:00+08:00','2026-12-30','day'),false);
    eq(at('2026-12-31T02:00:00+08:00','2026-12-29','night'),false);
    eq(at('2026-12-31T10:00:00+08:00','2026-12-31','day'),true);""")


def test_stale_quotes_are_not_shown_as_current():
    node("let LIVE={date:'2026-12-30',quotes:{'2330':{p:1}}},MARKET={dataDate:'2026-12-31'};\n" + fn("listQuote") + """
    eq(listQuote('2330'),null); MARKET.dataDate='2026-12-30'; eq(listQuote('2330'),{p:1}); eq(listQuote('9999'),null);""")


def test_stock_link_opens_after_stocks_load():
    assert "openFromHash()" in fn("loadStocks")


def test_core_preset_keeps_system_alerts():
    core = re.search(r"var core = \{(.*?)\}", JS).group(1)
    assert "system:1" in core and "streak" not in core and "flow" not in core


def test_merged_views_still_reachable():
    # 併掉的頁面，內容要在新的地方看得到
    assert '"💰 成交金額"' in fn("intraBox")          # 原本的「查詢 → 熱門」
    sh = fn("shadowPage")
    for t in ("kellyBox(P)", "compareChart(P)", "sh.onLocked", "L.actual", "F.triggered"):   # 原本在績效頁
        assert t in sh, t
    assert 'goPicksSub("sh")' in fn("corePerfTable")


def test_unknown_sector_code_in_cache_gets_a_name(tmp_path):
    import json
    from datetime import datetime
    from dt import sources
    from dt.debug import Run
    path = tmp_path / "sectors.json"
    path.write_text(json.dumps({"date": datetime.now(sources.TZ).isoformat(), "map": {"9103": "91", "2330": "半導體"}}), encoding="utf-8")
    assert sources.load_sectors(Run("unit"), {}, str(path)) == {"9103": "存託憑證", "2330": "半導體"}
