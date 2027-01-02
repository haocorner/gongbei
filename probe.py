"""看來源回應裡的日期欄位長什麼樣（正確日期、假日各一次）。"""
import json, sys, time
sys.path.insert(0, sys.argv[1])
from dt import sources as S
from dt.debug import Run
cfg = json.load(open(sys.argv[1] + "/config.json", encoding="utf-8")); run = Run("probe"); run.save_raw = lambda *a: None
from datetime import date
for mk in ("tpex", "twse"):
    for d in (date(2025, 10, 2), date(2026, 12, 31), date(2025, 10, 4)):
        fmt = {"yyyymmdd": d.strftime("%Y%m%d"), "yyyy": d.strftime("%Y"), "mm": d.strftime("%m"), "dd": d.strftime("%d"), "roc_slash": f"{d.year - 1911}/{d.month:02d}/{d.day:02d}"}
        for u in cfg["endpoints"][f"{mk}_quotes_by_date"]:
            try:
                with run.step("p") as st: o = S.get_json(st, u.format(**fmt), cfg)
                top = {k: v for k, v in o.items() if not isinstance(v, (list, dict))}
                tb = [{k: v for k, v in t.items() if not isinstance(v, (list, dict))} | {"n": len(t.get("data") or [])} for t in o.get("tables") or []]
                print("PROBE", d, u[:70], json.dumps(top, ensure_ascii=False)[:400], "TABLES", json.dumps([t for t in tb if t["n"]][-2:], ensure_ascii=False)[:600], "ROW", str((([t for t in o.get("tables") or [] if t.get("data")] or [{"data": [[]]}])[0]["data"][0]))[:150])
            except Exception as e: print("PROBE", d, u[:70], "ERR", repr(e)[:200])
            time.sleep(2)
