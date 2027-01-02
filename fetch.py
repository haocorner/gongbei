"""用法：python fetch.py <main 的 daytrade 目錄> market|<開始> <結束> <標籤> [inst]"""
import csv, gzip, io, json, os, sys, time, urllib.parse, urllib.request
from datetime import date, timedelta
OUT = os.path.abspath("data"); R = os.path.abspath(sys.argv[1]); sys.path.insert(0, R); os.chdir(R)
from dt import sources as S, overview as O, disposal as D
from dt.debug import Run
cfg = json.load(open("config.json", encoding="utf-8")); cfg["endpoints"]["tpex_quotes_by_date"] = cfg["endpoints"]["tpex_quotes_by_date"][:1]   # 舊版備援網址會回別天的資料（2025-10-02）
run = Run("history"); run.save_raw = lambda *a: None
FROM, TO = "2023-12-01", "2026-12-28"


def months(a, b):
    y, m = int(a[:4]), int(a[5:7])
    while f"{y}-{m:02d}" <= b[:7]:
        yield f"{y}-{m:02d}-01"; y, m = (y, m + 1) if m < 12 else (y + 1, 1)


def index(mk, a, b):
    out = {}
    for m in months(a, b):
        for k in range(3):
            try:
                with run.step(f"idx:{mk}:{m}") as st:
                    if mk == "TWSE":
                        rows = S.get_json(st, f"{O.TWSE}/afterTrading/FMTQIK?date={O._d8(m)}&response=json", cfg).get("data") or []
                    else:
                        rows = [r for t in O._tables(S.get_json(st, f"{O.TPEX}/afterTrading/tradingIndex?date={O._slash(m)}&response=json", cfg)) for r in t.get("data") or []]
                    got = {O._iso(r[0]): [S.num(r[4]), S.num(r[5]), S.num(r[2])] for r in rows}
                    if not got: raise ValueError("空的")
                    out.update(got)
                if got: break
            except Exception as e:
                print("retry", mk, m, e)
            time.sleep(10)
    return out


def dump(name, obj):
    os.makedirs(OUT, exist_ok=True)
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()
    open(os.path.join(OUT, name + ".json.gz"), "wb").write(gzip.compress(raw, 9, mtime=0)); print("存", name, len(raw))


if sys.argv[2] == "market":
    out = {"twse": index("TWSE", FROM, TO), "tpex": index("TPEX", FROM, TO), "fut": [], "disp": []}
    for m in months(FROM, TO):
        a = date.fromisoformat(m); b = (a + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        fmt = {"start8": a.strftime("%Y%m%d"), "end8": b.strftime("%Y%m%d"), "start_slash": a.strftime("%Y/%m/%d"), "end_slash": b.strftime("%Y/%m/%d")}
        for key, mk in (("twse_punish_hist", "TWSE"), ("tpex_disposal_hist", "TPEX")):
            try: out["disp"] += [[d["code"], d["start"], d["end"]] for d in D.norm_disposal(D._rows(run, cfg, key, **fmt), mk)]
            except Exception as e: print("disp", key, m, e)
        try:
            rows = O._taifex_csv(f"{O.TAIFEX_WWW}/futDataDown", {"down_type": "1", "commodity_id": "TX", "queryStartDate": fmt["start_slash"], "queryEndDate": fmt["end_slash"]}, cfg)
            if m == FROM: print(rows[:3])
            out["fut_head"] = rows[0]; out["fut"] += [r for r in rows[1:] if len(r) > 10]
        except Exception as e: print("fut", m, repr(e)[:200])
        time.sleep(3)
    print({k: len(v) for k, v in out.items()}); dump("market", out); sys.exit()

a, b, label, mkt = sys.argv[2:6]; only_inst = len(sys.argv) > 6      # mkt：T 上市／O 櫃買，分開抓，一邊掛掉不影響另一邊
name = f"{label}-{mkt}"; path = os.path.join(OUT, name + ".json.gz")
out = json.load(gzip.open(path)) if os.path.exists(path) else {}       # 接著上次的進度
twse = json.load(gzip.open(os.path.join(OUT, "market.json.gz")))["twse"]; days = [d for d in sorted(twse) if a <= d <= b]
KEYS = ("open", "high", "low", "close", "change", "volume", "value"); bad = 0; t0 = time.time()
todo = [d for d in days if d not in out]; print("交易日", len(days), "待抓", len(todo))
def busy():      # 每日更新正在跑就讓路，不跟它搶櫃買
    try:
        q = urllib.request.Request(f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/dt.yml/runs?status=in_progress&per_page=1", headers={"Authorization": "Bearer " + os.environ["GH"]})
        return json.load(urllib.request.urlopen(q, timeout=20))["total_count"] > 0
    except Exception as e: print("查不到每日更新狀態", repr(e)[:100]); return False


last = []        # 最近 30 天的成敗：失敗超過 8 天就停
for n, d in enumerate(todo, 1):
    while n % 5 == 1 and busy(): print("每日更新在跑，等 60 秒", d); time.sleep(60)
    try:
        q = {} if only_inst else {c: [mkt] + [r.get(k) for k in KEYS] for c, r in S.fetch_by_date(run, cfg, "twse" if mkt == "T" else "tpex", date.fromisoformat(d)).items()}
        if not only_inst and len(q) < 300: raise ValueError(f"行情只有 {len(q)} 檔")
        i = (S.fetch_inst_twse_by_date if mkt == "T" else S.fetch_inst_tpex_by_date)(run, cfg, d)
        out[d] = {"q": q, "i": {c: [v["foreign"], v["trust"]] for c, v in i.items() if len(c) == 4 and c[0] != "0"}, "done": mkt}; bad = 0; last.append(0)
    except Exception as e:
        bad += 1; last.append(1); print("失敗", d, repr(e)[:200])
        if bad >= 3: print("連續失敗 3 天，來源可能掛了，先停"); break
    if sum(last[-30:]) > 8: print("最近 30 天失敗超過 8 天，先停"); break
    time.sleep(1)
    if n % 30 == 0: dump(name, out)
    if time.time() - t0 > 100 * 60: print("時間到，先存檔"); break
dump(name, out); print("完成", len(out), "/", len(days))
