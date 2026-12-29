"""日快照 → 個股序列（九策略共用）：還原除權息、股票池、法人、大盤與產業。

時間點：第 t 天的任何判斷只用 t 當天收盤（含）以前的資料；t 之後的資料只會讓整條還原序列等比例縮放，
比值類指標不變，所以晚點再跑也不會改掉以前的訊號（tests/test_strategies.py 有驗證）。

除權息：快照沒有存除權息參考價。上市除權息日來源的漲跌價差是 0（prev_close 會等於當天收盤）、上櫃是空白，
直接拿 prev_close 當參考價會把當天整天的漲跌一起抹掉。這裡的處理順序：
  1. refs：盤後暫定快照（MIS）帶到的真參考價（每日更新時順手記下，見 engine.record_refs）
  2. 其他日子的 prev_close 與前一日收盤不同、且不是上面兩種假值 → 直接用
  3. 都沒有 → 推估：開盤價 ÷ (1 + 當天全市場開盤跳空中位數)，不高於前收；bars.est 會標記，回測另列排除後的結果

鉅額交易：來源的成交量含盤後鉅額，均價會落在當天高低點外（例：2535 在 2026-12-21，量是平常 198 倍）。
這種日子的量與金額改用前 20 個成交日的中位數，不然會被當成爆量突破。
"""
from collections import deque
from statistics import median

from .. import regime
from ..marks import mkt_min
from ..screen import round_down
from ..swing import RULES as SWING_RULES

MIN_RUN = 66          # 至少連續 66 個交易日都有成交才進股票池（算得出 5 天前的季線）；停牌、減資、新上市會重新累積
MIN_INST = 100        # 該市場當天法人資料少於這個檔數＝當天沒資料（不當成 0）
HALT_JUMP = 0.25      # 停牌後恢復交易，參考價差超過 25% 才當成減資／分割調整


def is_stock(c):
    return len(c) == 4 and c.isdigit() and not c.startswith("00")


def mean(xs):
    return sum(xs) / len(xs)


class Bars:
    """一檔的序列，長度＝交易日數，沒成交的日子是 None。o/h/l/c 為還原價，v/f/t 為還原股數（外資、投信），val 為原始成交金額。"""
    __slots__ = ("code", "name", "market", "o", "h", "l", "c", "v", "val", "f", "t", "k", "run", "locked_up", "locked_dn", "est")

    def __init__(self, code, name, market, n):
        self.code, self.name, self.market = code, name, market
        for a in ("o", "h", "l", "c", "v", "val", "f", "t"):
            setattr(self, a, [None] * n)
        self.k, self.run = [1.0] * n, [0] * n
        self.locked_up, self.locked_dn, self.est = [False] * n, [False] * n, [False] * n

    def ma(self, t, n):
        return mean(self.c[t - n + 1:t + 1])

    def inst(self, t, n):
        """近 n 日外資＋投信淨買超股數；其中任何一天沒資料回 None（缺資料不能當成沒賣）。"""
        f, tr = self.f[t - n + 1:t + 1], self.t[t - n + 1:t + 1]
        return None if None in f or None in tr or len(f) < n else sum(f) + sum(tr)


class Panel:
    def __init__(self, snaps, sectors=None, taiex=None, refs=None):
        self.snaps = [s for s in snaps if s and s.get("quotes")]
        self.dates = [s["date"] for s in self.snaps]
        self.T = len(self.dates)
        self.sectors, self.taiex, refs = sectors or {}, taiex or {}, refs or {}
        self.min_value, self.min_tpex = SWING_RULES["min_value"], SWING_RULES["min_value_tpex"]   # 流動性門檻與波段推薦同一套
        self.bars, self._pool, self._flow, self._regime = {}, {}, {}, {}
        self._build(refs)

    # ---------- 建序列 ----------
    def _build(self, refs):
        inst_ok = []
        for s in self.snaps:
            n = {"TWSE": 0, "TPEX": 0}
            ins = s.get("inst") or {}
            for c, q in s["quotes"].items():
                if c in ins and q.get("market") in n:
                    n[q["market"]] += 1
            inst_ok.append({m: x >= MIN_INST for m, x in n.items()})
        self.inst_ok = inst_ok
        past = {}                     # 代號 → 最近 20 個成交日的 [(量, 金額)]
        prev = {}                     # 代號 → (上次有成交的日序, 原始收盤)
        for i, s in enumerate(self.snaps):
            day, ins, gaps, todo = s["date"], s.get("inst") or {}, [], []
            known = refs.get(day) or {}
            for code, q in s["quotes"].items():
                if not is_stock(code) or not all(q.get(x) and q[x] > 0 for x in ("high", "low", "close", "volume")):
                    continue
                b = self.bars.get(code)
                if b is None:
                    b = self.bars[code] = Bars(code, q.get("name", code), q.get("market"), self.T)
                o = q.get("open") or q["close"]
                b.o[i], b.h[i], b.l[i], b.c[i] = o, q["high"], q["low"], q["close"]
                b.v[i], b.val[i], b.name = q["volume"], q.get("value") or 0, q.get("name") or b.name
                h, avg = past.setdefault(code, deque(maxlen=20)), b.val[i] / b.v[i]
                if len(h) == 20 and not q["low"] * 0.999 <= avg <= q["high"] * 1.001:
                    b.v[i], b.val[i] = min(b.v[i], median(x for x, _ in h)), min(b.val[i], median(y for _, y in h))
                h.append((b.v[i], b.val[i]))
                if inst_ok[i].get(q.get("market")):
                    r = ins.get(code) or {}
                    b.f[i], b.t[i] = r.get("foreign") or 0, r.get("trust") or 0
                j, pc = prev.get(code, (None, None))
                prev[code] = (i, q["close"])
                if j is None:
                    b.run[i] = 1
                    continue
                gap1 = j == i - 1
                b.run[i] = b.run[j] + 1 if gap1 else 1
                ref, est = self._ref(q, pc, known.get(code) if gap1 else None)
                if gap1:
                    if est:
                        todo.append((b, i, pc, o))
                    else:
                        if abs(ref / pc - 1) < 1e-4:
                            gaps.append(o / pc - 1)
                        self._mark(b, i, ref / pc, ref)
                else:   # 停牌後恢復：只處理減資、分割這種大幅調整；一般沒成交的冷門股不調
                    x = (o if est else ref) / pc
                    b.est[i] = est and abs(x - 1) > HALT_JUMP
                    self._mark(b, i, x if abs(x - 1) > HALT_JUMP else 1.0, pc * x)
            g = median(gaps) if gaps else 0.0
            for b, i_, pc, o in todo:
                ref = min(pc, o / (1 + g))
                b.est[i_] = True
                self._mark(b, i_, ref / pc, ref)
        for b in self.bars.values():   # 由後往前累乘 → 還原到最後一天的價格
            f = 1.0
            for i in range(self.T - 1, -1, -1):
                r, b.k[i] = b.k[i], f
                if b.c[i] is not None:
                    for a in ("o", "h", "l", "c"):
                        getattr(b, a)[i] *= f
                    for a in ("v", "f", "t"):
                        if getattr(b, a)[i] is not None:
                            getattr(b, a)[i] /= f
                f *= r

    @staticmethod
    def _ref(q, pc, known):
        """(參考價, 是否需要推估)。"""
        if known:
            return known, False
        ch, p, c = q.get("change"), q.get("prev_close"), q["close"]
        if ch is None:                                             # 上櫃除權息日漲跌欄是文字，prev_close 補的是前收
            return pc, True
        if ch == 0 and p == c and abs(c / pc - 1) > 1e-4:          # 上市除權息日（X 不比價）
            return pc, True
        return p or pc, False

    @staticmethod
    def _mark(b, i, ratio, ref):
        b.k[i] = ratio                                             # 暫存單日調整比，_build 最後換成累乘
        lim_up, lim_dn = round_down(ref * 1.1), ref * 0.9
        b.locked_up[i] = b.o[i] >= lim_up - 1e-6                   # 開盤就漲停：買不到
        b.locked_dn[i] = b.h[i] == b.l[i] and b.h[i] <= lim_dn * 1.005   # 整天鎖跌停：賣不掉

    # ---------- 查詢 ----------
    def inst_gaps(self):
        """法人資料中間漏掉的日子 ["2026-09-01 上市"]。漏一天，要看 20 天法人的策略就會停 20 個交易日。"""
        out = []
        for m, name in (("TWSE", "上市"), ("TPEX", "上櫃")):
            ok = [x[m] for x in self.inst_ok]
            if True in ok:
                a, z = ok.index(True), self.T - 1 - ok[::-1].index(True)
                out += [f"{self.dates[i]} {name}" for i in range(a, z) if not ok[i]]
        return sorted(out)

    def tradable(self, code, t):
        b = self.bars.get(code)
        return bool(b and b.run[t] >= MIN_RUN and mean(b.val[t - 19:t + 1]) >= mkt_min(self.min_value, b.market, self.min_tpex))

    def pool(self, t):
        """第 t 天的股票池：連續成交滿 66 日、20 日均成交值達門檻。"""
        if t not in self._pool:
            self._pool[t] = [c for c in self.bars if self.tradable(c, t)]
        return self._pool[t]

    def index_ret(self, t, n):
        """加權指數 n 個交易日報酬；缺資料回 None。"""
        a, b = (self.taiex.get(self.dates[t - n]) if t >= n else None), self.taiex.get(self.dates[t])
        return b / a - 1 if a and b else None

    def regime(self, t):
        """第 t 天收盤後看到的盤勢（沿用 regime.py 的定義）；資料不足回 None。"""
        if t not in self._regime:
            by = {d: s for d, s in zip(self.dates[max(0, t - 26):t + 1], self.snaps[max(0, t - 26):t + 1])}
            r = regime.regime_for("9999-12-31", load=by.get, dates=list(by))
            self._regime[t] = r["label"] if r else None
        return self._regime[t]

    def sector_flow(self, t):
        """{產業: 資金流向列}：直接用網站的 web.sector_flow（含輪替分數），法人 5 日買超沒資料就給 None（輪替分數以中性計）。"""
        if t not in self._flow:
            from ..web import sector_flow
            f5 = {}
            if t >= 4:
                for c, b in self.bars.items():
                    n, g = b.inst(t, 5), self.sectors.get(c)
                    if n is not None and g and b.c[t]:
                        f5[g] = f5.get(g, 0.0) + n * b.c[t] / 1e8
            sf = sector_flow(self.snaps[max(0, t - 20):t + 1], self.sectors, {g: {"f5": x} for g, x in f5.items()}) if self.sectors else None
            self._flow[t] = {r["s"]: r for r in (sf or {}).get("rows", [])}
        return self._flow[t]
