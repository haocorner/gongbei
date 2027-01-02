"""網頁與紀錄修正（2027-01-02）：九策略點單一策略名單不換、休市日誤報停擺、被擋候選永遠 0 筆、未平倉比拿錯欄。"""
import json
import re
import subprocess
from pathlib import Path

from dt import outlook, paper, rebound, swing

DOCS = Path(__file__).resolve().parents[2] / "docs"
JS = (DOCS / "app.js").read_text(encoding="utf-8")
STRAT = (DOCS / "strategies.html").read_text(encoding="utf-8")


def fn(name, src=JS):
    return re.search(r"^function %s\((?:.*\}(?:\s*//.*)?$|[\s\S]*?^\}$)" % name, src, re.M).group(0)


def node(code):
    subprocess.run(["node", "-e", "const eq=(a,b)=>{if(JSON.stringify(a)!==JSON.stringify(b)){console.error(a,'!=',b);process.exit(1)}};\n" + code], check=True)


def test_single_strategy_list_renders():
    # picks() 裡有同名的 off 陣列，蓋掉算百分比的 off()，點任何單一策略都當掉、名單停在「全部」不會換
    helpers = [n for n in re.findall(r"^function (\w+)\(", STRAT, re.M)]
    body = fn("picks", STRAT)
    names = {m for d in re.findall(r"\bvar ([^;]*);", body) for m in re.findall(r"(?:^|, )(\w+) =", d)}
    assert not names & set(helpers), names & set(helpers)


def test_prices_shown_are_tradable():
    for src in (JS, STRAT):
        pre = fn("tick") + "\n" + fn("r2") + "\n" if src is JS else ""
        node(pre + fn("tk", src) + """
        eq([168.21,218.57,45.44,1018.5,9.123,null].map(tk),[168,218.5,45.45,1020,9.12,null]);""")


def test_holiday_is_not_a_stalled_feed():
    node(fn("liveStalled") + """
    const P={tradeDate:'2027-01-04'},L={date:'2026-12-31'};
    eq(liveStalled(P,L,'2026-12-31','2027-01-02 11:00'),false);
    eq(liveStalled(P,L,'2026-12-31','2027-01-04 08:30'),false);
    eq(liveStalled(P,L,'2026-12-31','2027-01-04 09:30'),true);
    eq(liveStalled(P,L,'2027-01-04','2027-01-04 19:00'),true);
    eq(liveStalled(P,{date:'2027-01-04'},'2026-12-31','2027-01-04 09:30'),false);
    eq(liveStalled(null,null,null,'2027-01-04 09:30'),false);""")


def test_title_names_the_trading_day():
    node(fn("md") + "\n" + fn("picksTitle") + """
    eq(picksTitle({tradeDate:'2027-01-04'},'2027-01-02 11:00'),'01/04（一）候選');
    eq(picksTitle({tradeDate:'2027-01-04'},'2027-01-04 08:00'),'今日候選'); eq(picksTitle(null,'2027-01-04 08:00'),'今日候選');""")


def test_bias_warning_stops_after_the_morning_run():
    node(fn("md") + "\n" + fn("biasMsg") + """
    const P={tradeDate:'2027-01-04',generatedAt:'2027-01-02T10:38:15+08:00'};
    eq(biasMsg(P,-53.9,'2027-01-02 11:00').indexOf('01/04')>0,true); eq(biasMsg(P,-10,'2027-01-02 11:00'),'');
    eq(biasMsg(P,-53.9,'2027-01-04 10:00'),'');
    eq(biasMsg({...P,generatedAt:'2027-01-04T06:09:00+08:00'},-53.9,'2027-01-04 06:30'),'');
    eq(biasMsg({...P,outlookFilter:{before:3,after:0}},-53.9,'2027-01-04 10:00'),'🔴 大盤偏空，今天不做多（取消 3 檔）');""")


def test_every_shadow_card_says_what_it_compares():
    sh = fn("shadowPage")
    what = re.search(r"var WHAT = \{([\s\S]*?)\};", sh).group(1)
    for name in re.findall(r'\badd\("[^"]+", "([^"]+)"', sh):
        assert '"%s": "' % name in what, name


def test_blocked_candidates_are_counted(tmp_path, monkeypatch):
    # 檢討檔沒有 whatIf 欄位，以前一直是 0 筆
    monkeypatch.chdir(tmp_path)
    for d in ("reviews", "picks", "flow"):
        (tmp_path / "data" / d).mkdir(parents=True)
    pick = {"symbol": "2330", "name": "台積電", "entryPrice": 100.0, "stopPrice": 97.0, "targetPrice": 104.0, "openMin": 98.0, "openMax": 99.5}
    row = {"symbol": "2330", "name": "台積電", "entry": 100.0, "stop": 97.0, "target": 104.0, "open": 101.0, "high": 102.0, "low": 100.5, "close": 101.5, "result": "gap", "rank": 1}
    (tmp_path / "data/picks/2026-12-30.json").write_text(json.dumps({"tradeDate": "2026-12-30", "picks": [pick], "shorts": []}), encoding="utf-8")
    (tmp_path / "data/reviews/2026-12-30.json").write_text(json.dumps({"date": "2026-12-30", "longs": [row], "shorts": []}), encoding="utf-8")
    assert paper.build()["secondEntry"]["n"] == 1


def test_put_call_note_uses_open_interest_and_matches_the_chart_page():
    plan = outlook.options_plan(38835, {"score": 0, "label": "中性"}, {}, {}, None, 45.84)
    line = next(x for x in plan["context"] if "Put/Call" in x)
    assert "46%" in line and "高於 100% 偏多" in line and "高於 100% 偏多" in JS
    assert "_pcr[d][1]" in Path(outlook.__file__).read_text(encoding="utf-8")


def test_price_below_zone_is_not_called_in_zone():
    e = {"buyLow": 328.5, "buyHigh": 342, "chase": 342, "stop": 308.5, "trigger": 300, "tight": False}
    assert rebound.advice("turn", 322, e)[0] == "zone" and "下面" in rebound.advice("turn", 322, e)[1]
    assert "已在參考進場區" in rebound.advice("turn", 330, e)[1]


def test_waiting_swing_plans_say_why():
    up = [100 + i * 0.5 for i in range(120)]
    for closes, rsi in ((up, 80), (up[::-1], 30), (up + [140] * 5, 50)):
        for p in swing.plans(closes, rsi=rsi, yoy=10, mom=5):
            assert p["state"] == "可進" or p["invalid"], p
