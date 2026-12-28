"""一次性量測：MIS 每批檔數／是否重用連線對回應時間的影響（請求量低於平常盤中一輪的節奏）。"""
import http.client, json, sys, time, urllib.parse, urllib.request
sys.path.insert(0, "daytrade")
from dt.live import UA, load_universe_stocks
H = "mis.twse.com.tw"
U = [f"{'tse' if s.get('mkt') == 'TWSE' else 'otc'}_{s['code']}.tw" for s in load_universe_stocks("docs/data")]
path = lambda ex: "/stock/api/getStockInfo.jsp?ex_ch=" + urllib.parse.quote("|".join(ex), safe="|_.") + f"&json=1&delay=0&_={int(time.time()*1000)}"
conn = None
def ask(ex, keep):
    global conn
    t = time.time()
    try:
        if not keep or conn is None:
            if conn: conn.close()
            conn = http.client.HTTPSConnection(H, timeout=8)
        conn.request("GET", path(ex), headers=UA)
        r = conn.getresponse(); b = r.read()
        hd = {k: v for k, v in r.getheaders() if k.lower() in ("connection", "keep-alive", "server", "content-encoding", "retry-after")}
        try: n = len(json.loads(b)["msgArray"])
        except Exception as e: n = f"BAD {r.status} {b[:60]!r}"
        return round(time.time() - t, 2), n, len(b), hd
    except Exception as e:
        if conn: conn.close()
        conn = None
        return round(time.time() - t, 2), "ERR " + repr(e)[:90], 0, {}
def show(tag, rows):
    print(tag); [print("  ", *r) for r in rows]
    ok = [r[0] for r in rows if isinstance(r[1], int)]
    print("   => ok", len(ok), "/", len(rows), "sum", round(sum(r[0] for r in rows), 1), flush=True)
def rnd(size, keep, gap=0):
    out = []
    for i in range(0, len(U), size):
        out.append(ask(U[i:i+size], keep)); time.sleep(gap)
    return out
for k in range(2):
    show(f"A new-conn 40 back-to-back #{k}", rnd(40, False)); time.sleep(30)
    show(f"B keep-alive 40 back-to-back #{k}", rnd(40, True)); time.sleep(30)
    for size in (80, 120, 160):
        show(f"C keep-alive {size} gap2 #{k}", rnd(size, True, 2)); time.sleep(20)
