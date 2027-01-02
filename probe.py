"""用真的櫃買網站確認：只剩舊版網址時，日期對的收、不對的不收。"""
import json, sys
from datetime import date
sys.path.insert(0, sys.argv[1])
from dt import sources as S
from dt.debug import Run
for which, pick in (("只有舊網址", slice(1, None)), ("正常設定", slice(None))):
    for d in (date(2025, 10, 2), date(2026, 12, 31)):
        cfg = json.load(open(sys.argv[1] + "/config.json", encoding="utf-8")); e = cfg["endpoints"]; e["tpex_quotes_by_date"] = e["tpex_quotes_by_date"][pick]
        run = Run("probe"); run.save_raw = lambda *a: None; o = S.fetch_by_date(run, cfg, "tpex", d)
        print("PROBE", which, d, len(o), (o.get("1259") or {}).get("close"), [str(w)[:160] for w in run.steps[0].warnings][:2])
