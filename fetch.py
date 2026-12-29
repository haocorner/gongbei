"""用法：python fetch.py <main 的 daytrade 目錄> market|<開始> <結束> <標籤> [inst]"""
import csv, gzip, io, json, os, sys, time, urllib.parse, urllib.request
from datetime import date, timedelta
OUT = os.path.abspath("data"); R = os.path.abspath(sys.argv[1]); sys.path.insert(0, R); os.chdir(R)
from dt import sources as S, overview as O, disposal as D
from dt.debug import Run
cfg = json.load(open("config.json", encoding="utf-8")); run = Run("history"); run.save_raw = lambda *a: None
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

a, b, label = sys.argv[2:5]; only_inst = len(sys.argv) > 5
days = sorted(d for d in index("TWSE", a, b) if a <= d <= b); print("交易日", len(days), days[:1], days[-1:]); out = {}


def one(d):
    x = out.setdefault(d, {"q": {}, "i": {}}); dd = date.fromisoformat(d)
    if not only_inst:
        for mk, c in (("twse", "T"), ("tpex", "O")):
            if any(v[0] == c for v in x["q"].values()): continue
            try:
                for code, q in S.fetch_by_date(run, cfg, mk, dd).items():
                    x["q"][code] = [c] + [q.get(k) for k in ("open", "high", "low", "close", "change", "volume", "value")]
            except Exception as e: print("q", d, mk, e)
    for tag, fn in (("T", S.fetch_inst_twse_by_date), ("O", S.fetch_inst_tpex_by_date)):
        if tag in x.get("done", ""): continue
        try:
            for code, v in fn(run, cfg, d).items():
                if len(code) == 4 and code[0] != "0": x["i"][code] = [v["foreign"], v["trust"]]
            x["done"] = x.get("done", "") + tag
        except Exception as e: print("i", d, tag, e)


def ok(d):
    x = out.get(d, {}); return "T" in x.get("done", "") and "O" in x.get("done", "") and (only_inst or {v[0] for v in x["q"].values()} == {"T", "O"})


for d in days: one(d)
for k in range(2):
    miss = [d for d in days if not ok(d)]
    if miss: print("補抓", len(miss)); time.sleep(60); [one(d) for d in miss]
print("缺", [d for d in days if not ok(d)]); dump(label, out)
