"""一次性驗證：新版連線與掃描程式對真的 MIS 跑 3 輪（收盤後）。"""
import json, sys, time
from datetime import datetime
sys.path.insert(0, "daytrade")
from dt import live
U = [f"{'tse' if s.get('mkt') == 'TWSE' else 'otc'}_{s['code']}.tw" for s in live.load_universe_stocks("docs/data")]
ch = [U[i:i+live.SCAN_BATCH] for i in range(0, len(U), live.SCAN_BATCH)]
m, scan, mon = live.Mis(), live.new_scan(), live.Monitor({}, live.live_cfg({}))
for k in range(3):
    t = time.time(); _, a = m.fetch(["tse_t00.tw", "otc_o00.tw"]); t1 = time.time()
    live.scan_universe(mon, m, ch, lambda: datetime.now(live.TZ), scan)
    print("poll", round(t1 - t, 2), [x["c"] for x in a], "scan", round(time.time() - t1, 2), "stocks", len(mon.quotes), flush=True)
    time.sleep(15)
print(json.dumps(live.scan_summary(scan), ensure_ascii=False)); print(json.dumps(m.summary(), ensure_ascii=False)); print(m.notes)
