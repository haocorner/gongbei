"""2027-01-02：櫃買舊版備援網址不理會日期參數，永遠回最新一天；補抓 2025-10-02 時混進別天的價格。回應的日期不對就不收。"""
from datetime import date

import run as R
from dt import sources as S, store
from dt.debug import Run, StepError

FIELDS = ["代號", "名稱", "收盤", "漲跌", "開盤", "最高", "最低", "成交股數", "成交金額(元)"]
CFG = {"endpoints": {"tpex_quotes_by_date": ["new?d={yyyymmdd}", "old?d={roc_slash}"]}, "min_rows": {"tpex": 1},
       "field_aliases": {"quotes": {"code": ["代號"], "name": ["名稱"], "open": ["開盤"], "high": ["最高"], "low": ["最低"],
                                    "close": ["收盤"], "change": ["漲跌"], "volume": ["成交股數"], "value": ["成交金額(元)"], "date": ["Date"]}}}


def _resp(day, close="76.2"):
    o = {"stat": "ok", "tables": [{"fields": FIELDS, "data": [["1259", "安心", close, "+0.1", "75", "77", "74", "1,000", "76,200"]]}]}
    return {**o, "date": day} if day else o


def _fetch(monkeypatch, new, old, d=date(2025, 10, 2)):
    def get(st, url, cfg):
        r = new if url.startswith("new") else old
        if r is None:
            raise StepError("逾時")
        return r
    monkeypatch.setattr(S, "get_json", get)
    run = Run("t")
    return S.fetch_by_date(run, CFG, "tpex", d), run


def test_backup_with_other_day_is_rejected(monkeypatch):
    out, run = _fetch(monkeypatch, None, _resp("20261231"))
    assert out == {} and run.steps[0].status == "warn"
    assert any("2026-12-31" in str(w) and "2025-10-02" in str(w) for w in run.steps[0].warnings)


def test_backup_with_right_day_still_works(monkeypatch):
    out, _ = _fetch(monkeypatch, None, _resp("20251002"))
    assert out["1259"]["close"] == 76.2


def test_main_source_and_missing_date_unchanged(monkeypatch):
    assert _fetch(monkeypatch, _resp("20251002", "59.0"), _resp("20261231"))[0]["1259"]["close"] == 59.0
    assert _fetch(monkeypatch, _resp(None, "59.0"), None)[0]["1259"]["close"] == 59.0      # 沒寫日期的來源照舊收
    assert _fetch(monkeypatch, _resp("20261231"), _resp("20251002", "59.0"))[0]["1259"]["close"] == 59.0   # 主來源日期不對也換下一個


def test_backfill_does_not_save_half_day(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    q = {"2330": {"code": "2330", "close": 10.0, "prev_close": 9.0, "market": "TWSE", "volume": 1, "value": 1}}
    monkeypatch.setattr(S, "fetch_by_date", lambda run, cfg, mk, d: dict(q) if mk == "twse" else {})
    monkeypatch.setattr(R.web, "build_web", lambda *a, **k: None)
    monkeypatch.setattr(R, "finish", lambda run, *a, **k: run)
    run = R.cmd_backfill({}, type("A", (), {"days": 5})())
    assert store.dates() == [] and any("櫃買沒有資料" in n for n in run.notes)
