"""營收、EPS 歷史：每期一個檔，記下「哪一天看到什麼數字」。

extra.json 只留最新一期，回頭套用會用到未來資料，所以從現在開始另外存。同一期數字被更正就多記一版，舊的不刪。
data/fundamentals/revenue-YYYY-MM.json：{"period", "stocks": {代號: [[抓到日, 營收億, 月增%, 年增%, 累計年增%], ...]}}
data/fundamentals/eps-YYYYQn.json：{"period", "stocks": {代號: [[抓到日, 累計 EPS], ...]}}
抓到日是本系統第一次看到的日期，不是公司公告日；一定不會早於公告，所以拿來回測是安全的。
"""
import json
import os
import re

from .. import store

DIR = os.path.join("data", "fundamentals")


def _num(x):
    try:
        return round(float(str(x).replace(",", "").replace("%", "").strip()), 2)
    except (TypeError, ValueError):
        return None


def _rows(kind, rows):
    """來源列 → {期別: {代號: [數值...]}}。期別看每家自己的欄位，不用整批第一家的。"""
    out = {}
    for r in rows or []:
        code = str(r.get("code") or "").strip()
        if not (len(code) == 4 and code.isdigit()):
            continue
        if kind == "revenue":
            m, rev = re.fullmatch(r"(\d{2,3})(\d{2})", str(r.get("ym") or "").strip()), _num(r.get("rev"))
            period = f"{int(m[1]) + 1911}-{m[2]}" if m and 1 <= int(m[2]) <= 12 else None
            val = [round(rev / 1e5, 2) if rev is not None else None, _num(r.get("mom")), _num(r.get("yoy")), _num(r.get("cyoy"))]
        else:
            y, q = str(r.get("y") or "").strip(), str(r.get("q") or "").strip()
            period = f"{int(y) + 1911}Q{q}" if y.isdigit() and q in "1234" and q else None
            val = [_num(r.get("eps"))]
        if period and any(x is not None for x in val):
            out.setdefault(period, {})[code] = val
    return out


def record(kind, rows, today):
    """把這次抓到的數字併進歷史；沒變就不寫檔。回傳新增或更正的筆數。"""
    n = 0
    for period, new in _rows(kind, rows).items():
        path = os.path.join(DIR, f"{kind}-{period}.json")
        if os.path.exists(path):
            doc = store.load_json(path)
            if not isinstance((doc or {}).get("stocks"), dict):
                raise ValueError(f"{path} 讀不出來，先不寫入，避免蓋掉歷史")
        else:
            doc = {"period": period, "stocks": {}}
        changed = 0
        for code, val in new.items():
            hist = doc["stocks"].setdefault(code, [])
            if not hist or hist[-1][1:] != val:
                if hist and hist[-1][0] == today:
                    hist.pop()             # 同一天內更正只留最後看到的
                hist.append([today, *val])
                changed += 1
        if changed:
            os.makedirs(DIR, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, path)
            n += changed
    return n


def known(asof, pe=None):
    """asof 當天（含）以前已經看到的最新營收與 EPS：{代號: {ym, yoy, cyoy, prevYoy, eps, q, pe}}。pe：{代號: 本益比}。"""
    files = sorted(os.listdir(DIR)) if os.path.isdir(DIR) else []
    out = {}
    for f in files:                        # 檔名依期別排序，後面的期別蓋掉前面的
        kind, _, period = f[:-5].partition("-")
        if not f.endswith(".json") or kind not in ("revenue", "eps"):
            continue
        for code, hist in ((store.load_json(os.path.join(DIR, f)) or {}).get("stocks") or {}).items():
            seen = [h for h in hist if h[0] <= asof]
            if not seen:
                continue
            e, h = out.setdefault(code, {"pe": (pe or {}).get(code)}), seen[-1]
            if kind == "revenue":
                y, m = int(period[:4]), int(period[5:7])
                prev = f"{y - (m == 1)}-{(m - 2) % 12 + 1:02d}"
                e.update(prevYoy=e.get("yoy") if e.get("ym") == prev else None, ym=period, yoy=h[3], cyoy=h[4])
            else:
                e.update(eps=h[1], q=int(period[-1]))
    return out
