/* 當沖 K線與條件查詢。純前端：讀 data/market.json 與 picks.json，所有指標在瀏覽器計算。 */
(function (root) {
"use strict";

var MA_PERIODS = [5, 10, 20, 60, 120];
var MA_COLORS = {5: "#f08c00", 10: "#1c7ed6", 20: "#ae3ec9", 60: "#868e96", 120: "#e64980"};

// ---------- 基礎計算（可在 node 測試） ----------
function sma(a, n) {
  var out = new Array(a.length).fill(null), sum = 0;
  for (var i = 0; i < a.length; i++) {
    sum += a[i];
    if (i >= n) sum -= a[i - n];
    if (i >= n - 1) out[i] = sum / n;
  }
  return out;
}
function mean(a) { var s = 0; for (var i = 0; i < a.length; i++) s += a[i]; return s / a.length; }
function tick(p) { if (p < 10) return 0.01; if (p < 50) return 0.05; if (p < 100) return 0.1; if (p < 500) return 0.5; if (p < 1000) return 1; return 5; }
function r2(x) { return Math.round(x * 100) / 100; }
function roundDown(p) { var t = tick(p); return r2(Math.floor(p / t + 1e-9) * t); }
function tk(p) { return p == null ? p : r2(Math.round(p / tick(p)) * tick(p)); }   // 換成掛得出去的價位
function roundUp(p) { var t = tick(p); return r2(Math.ceil(p / t - 1e-9) * t); }
function maxOf(a) { var m = -Infinity; for (var i = 0; i < a.length; i++) if (a[i] > m) m = a[i]; return m; }
function minOf(a) { var m = Infinity; for (var i = 0; i < a.length; i++) if (a[i] < m) m = a[i]; return m; }
function ema(a, n) {
  var out = new Array(a.length).fill(null), k = 2 / (n + 1), e = null;
  for (var i = 0; i < a.length; i++) { e = e == null ? a[i] : a[i] * k + e * (1 - k); out[i] = e; }
  return out;
}
// MACD(12,26,9)：DIF＝EMA12−EMA26、MACD(訊號線)＝DIF 的 EMA9、柱狀體＝DIF−MACD
function macd(c) {
  var e12 = ema(c, 12), e26 = ema(c, 26), dif = c.map(function (_, i) { return e12[i] - e26[i]; });
  var dea = ema(dif, 9);
  return {dif: dif, dea: dea, osc: dif.map(function (v, i) { return v - dea[i]; })};
}
// KD(9,3,3)：RSV＝(收−9日最低)/(9日最高−9日最低)×100；K、D 以 1/3 平滑，起始 50
function kd(p) {
  var K = [], D = [], k = 50, d = 50;
  for (var i = 0; i < p.c.length; i++) {
    var a = Math.max(0, i - 8), hi = maxOf(p.h.slice(a, i + 1)), lo = minOf(p.l.slice(a, i + 1));
    var rsv = hi > lo ? (p.c[i] - lo) / (hi - lo) * 100 : 50;
    k = k * 2 / 3 + rsv / 3; d = d * 2 / 3 + k / 3; K.push(k); D.push(d);
  }
  return {k: K, d: D};
}
// RSI(n)：Wilder 平滑
function rsi(c, n) {
  n = n || 14;
  if (c.length <= n) return null;
  var g = 0, l = 0, i;
  for (i = 1; i <= n; i++) { var x = c[i] - c[i - 1]; if (x > 0) g += x; else l -= x; }
  g /= n; l /= n;
  for (i = n + 1; i < c.length; i++) { var y = c[i] - c[i - 1]; g = (g * (n - 1) + Math.max(y, 0)) / n; l = (l * (n - 1) + Math.max(-y, 0)) / n; }
  if (g === 0 && l === 0) return 50;   // 全平盤：中性，不要誤判成過熱 100
  return l === 0 ? 100 : 100 - 100 / (1 + g / l);
}
function std(a) { var m = mean(a), s = 0; for (var i = 0; i < a.length; i++) s += (a[i] - m) * (a[i] - m); return Math.sqrt(s / a.length); }

function prep(s, dates, dispOn) {
  var idx = [], i;
  for (i = 0; i < s.c.length; i++) if (s.c[i] != null && s.h[i] != null && s.l[i] != null) idx.push(i);
  var g = function (a) { return idx.map(function (j) { return a[j]; }); };
  var p = {code: s.code, name: s.name, mkt: s.mkt, sec: s.sec || "", x: s.x || [], e: s.e || {}, f: s.f == null ? null : s.f,
           i: s.i == null ? null : s.i, pc: s.pc == null ? null : s.pc, dates: g(dates),
           h: g(s.h), l: g(s.l), c: g(s.c), v: g(s.v).map(function (v) { return v || 0; }),
           t: g(s.t).map(function (v) { return v || 0; })};
  p.o = idx.map(function (j) { return s.o[j] == null ? s.c[j] : s.o[j]; });
  p.dispOn = !!dispOn;
  p.ma = {};
  MA_PERIODS.forEach(function (n) { p.ma[n] = sma(p.c, n); });
  return p;
}

// 前 D 日平均振幅%（不含最新一天）：plan 與 metrics 共用同一套，至少 3 個振幅才算（資料太少不硬湊）
function amp5Of(p, D) {
  var L = p.c.length - 1, amp = [];
  for (var j = Math.max(1, L - D); j < L; j++) if (p.c[j - 1] > 0) amp.push((p.h[j] - p.l[j]) / p.c[j - 1] * 100);
  return amp.length >= 3 ? mean(amp) : null;
}

// 進場條件試算：與 Python dt/screen.py 的 evaluate() 同一套公式。lc＝做多設定（open_gap）；
// 沒傳就退回全域 MARKET.long（瀏覽器），node 測試傳參數即可，不依賴全域。
function plan(p, pr, D, lc) {
  var n = p.c.length;
  if (n < 2) return null;
  var L = n - 1, hi = p.h[L], lo = p.l[L];
  var entry = r2(hi + tick(hi));
  var amp5 = amp5Of(p, D);
  var stop, target, swing = maxOf(p.h.slice(Math.max(0, n - (D + 1))));
  if (pr.stop_amp && amp5) {
    stop = roundDown(entry * (1 - pr.stop_amp * amp5 / 100));
    target = roundDown(Math.min(entry * (1 + pr.target_amp * amp5 / 100), p.c[L] * 1.1));
  } else {
    var lowStop = roundDown(lo - tick(lo)), band = pr.low_stop_band || [0.97, 0.98];
    stop = (entry * band[0] <= lowStop && lowStop <= entry * band[1]) ? lowStop : roundDown(entry * (1 - pr.stop_pct));
    target = roundDown(Math.min(Math.max(swing, entry * (1 + pr.target_min_pct)), entry * (1 + pr.target_max_pct)));
  }
  var g = ((lc || (typeof MARKET !== "undefined" && MARKET && MARKET.long) || {}).open_gap), c0 = p.c[L];
  var openMin = g ? roundUp(c0 * (1 + g[0] / 100)) : null, openMax = g ? roundDown(c0 * (1 + g[1] / 100)) : null;
  var valid = stop > 0 && stop < entry && entry < target;
  var rr = valid ? (target - entry) / (entry - stop) : null;
  return {entry: entry, stop: stop, target: target, rr: rr, swing: swing, amp5: amp5, openMin: openMin, openMax: openMax, ok: valid && rr >= pr.rr_min};
}

// 做空試算：進場＝昨低下方一檔；停損＝昨高上方一檔（+2%～+3% 內才用，否則 +2%）；目標＝前波低點，限制在 -3%～-5%
function planShort(p, sc, D) {
  var n = p.c.length;
  if (n < 2) return null;
  var L = n - 1, hi = p.h[L], lo = p.l[L];
  var entry = r2(lo - tick(lo));
  var highStop = roundUp(hi + tick(hi)), band = sc.high_stop_band || [1.02, 1.03];
  var stop = (entry * band[0] <= highStop && highStop <= entry * band[1]) ? highStop : roundUp(entry * (1 + sc.stop_pct));
  var swing = minOf(p.l.slice(Math.max(0, n - (D + 1))));
  var target = roundUp(Math.max(Math.min(swing, entry * (1 - sc.target_min_pct)), entry * (1 - sc.target_max_pct)));
  var valid = target > 0 && target < entry && entry < stop;
  var rr = valid ? (entry - target) / (stop - entry) : null;
  return {entry: entry, stop: stop, target: target, rr: rr, swing: swing, ok: valid && rr >= sc.rr_min};
}

function metrics(p, crit, pr, sc, lc) {
  var n = p.c.length;
  if (n < 2) return null;
  var L = n - 1, c = p.c[L], pc = p.pc != null ? p.pc : p.c[L - 1], D = crit.avg_days || 5, j;
  var m = {code: p.code, close: c, chg: pc ? (c - pc) / pc * 100 : null, turnover: p.t[L] / 100};
  m.volRatio = null;
  if (L >= D) {
    var pv = mean(p.v.slice(L - D, L));
    m.volRatio = pv > 0 ? p.v[L] / pv : null;
  }
  m.amp5 = amp5Of(p, D);
  MA_PERIODS.forEach(function (k) {
    var v = p.ma[k][L];
    m["ma" + k] = v; m["aboveMa" + k] = v != null ? c > v : null;
  });
  m.bull = (m.ma5 != null && m.ma10 != null && m.ma20 != null && m.ma60 != null) ? (m.ma5 > m.ma10 && m.ma10 > m.ma20 && m.ma20 > m.ma60) : null;
  m.high20 = maxOf(p.h.slice(Math.max(0, n - 20))); m.low20 = minOf(p.l.slice(Math.max(0, n - 20)));
  m.high60 = n >= 60 ? maxOf(p.h.slice(n - 60)) : null; m.low60 = n >= 60 ? minOf(p.l.slice(n - 60)) : null;
  m.distHigh20 = (c / m.high20 - 1) * 100;
  m.distHigh60 = m.high60 ? (c / m.high60 - 1) * 100 : null;
  m.breakout20 = n >= 21 ? c > maxOf(p.h.slice(n - 21, n - 1)) : null;
  // 平台整理：前 10 日（不含今天）收盤價的高低差；突破＝收盤站上前 10 日最高價（boxBreak 另要求高低差 ≤ 10%）
  if (n >= 11) {
    var bc = p.c.slice(n - 11, n - 1), bh = maxOf(p.h.slice(n - 11, n - 1));
    m.boxWidth = minOf(bc) > 0 ? (maxOf(bc) / minOf(bc) - 1) * 100 : null;
    m.boxAbove = c > bh;
    m.boxBreak = m.boxWidth != null && m.boxWidth <= 10 && m.boxAbove;
  } else { m.boxWidth = null; m.boxAbove = null; m.boxBreak = null; }
  var ret = function (k) { return n > k ? (c / p.c[L - k] - 1) * 100 : null; };
  m.ret5 = ret(5); m.ret20 = ret(20); m.ret60 = ret(60);
  m.bias20 = m.ma20 != null ? (c / m.ma20 - 1) * 100 : null;
  var u = 0;
  for (j = L; j > 0 && p.c[j] > p.c[j - 1]; j--) u++;
  m.upDays = u;
  m.limitDown = m.chg != null ? m.chg <= crit.limit_down_pct : false;  // 沒有昨收時視為未跌停（與 Python 篩選一致）
  m.excluded = p.x.length > 0;
  m.foreign = p.f; m.trust = p.i;
  m.mkt = p.mkt; m.sec = p.sec;
  var pl = plan(p, pr, D, lc);
  m.entry = pl.entry; m.stop = pl.stop; m.target = pl.target; m.rr = pl.rr; m.planOk = pl.ok;
  m.limGap = pl.entry > 0 ? (c * 1.1 / pl.entry - 1) * 100 : null;   // 進場價離隔天漲停的距離%（Python 要求 entry ≤ 漲停×0.98，即此值 ≥ 2.04）
  var rng = p.h[L] - p.l[L];
  m.closePos = rng > 0 ? (c - p.l[L]) / rng : null;
  m.bear = (m.ma5 != null && m.ma10 != null && m.ma20 != null && m.ma60 != null) ? (m.ma5 < m.ma10 && m.ma10 < m.ma20 && m.ma20 < m.ma60) : null;
  m.breakdown20 = n >= 21 ? c < minOf(p.l.slice(n - 21, n - 1)) : null;
  var ps = planShort(p, sc, D);
  m.sEntry = ps.entry; m.sStop = ps.stop; m.sTarget = ps.target; m.rrShort = ps.rr; m.planOkShort = ps.ok;
  // 價格／成交量／漲跌幅
  m.open = p.o[L]; m.high = p.h[L]; m.low = p.l[L];
  m.distLow60 = m.low60 ? (c / m.low60 - 1) * 100 : null;
  m.vol = p.v[L];
  m.avgVol5 = L >= 5 ? mean(p.v.slice(L - 5, L)) : null;
  var pv20 = L >= 20 ? mean(p.v.slice(L - 20, L)) : null;
  m.volRatio20 = pv20 ? p.v[L] / pv20 : null;
  var vu = 0;
  for (j = L; j > 0 && p.v[j] > p.v[j - 1]; j--) vu++;
  m.volUpDays = vu;
  m.gap = pc ? (p.o[L] - pc) / pc * 100 : null;
  m.amp = pc ? (p.h[L] - p.l[L]) / pc * 100 : null;
  var dd = 0;
  for (j = L; j > 0 && p.c[j] < p.c[j - 1]; j--) dd++;
  m.downDays = dd;
  m.limitUp = m.chg != null ? m.chg >= -crit.limit_down_pct : null;
  // 技術指標
  [5, 10, 60].forEach(function (k) { m["bias" + k] = m["ma" + k] != null ? (c / m["ma" + k] - 1) * 100 : null; });
  if (n >= 35) {
    var md = macd(p.c);
    m.macdDif = md.dif[L]; m.macdDea = md.dea[L]; m.macdOsc = md.osc[L];
    m.macdGold = md.osc[L] > 0 && md.osc[L - 1] <= 0; m.macdDead = md.osc[L] < 0 && md.osc[L - 1] >= 0;
    m.macdAbove0 = md.dif[L] > 0;
  }
  if (n >= 10) {
    var k9 = kd(p);
    m.k9 = k9.k[L]; m.d9 = k9.d[L];
    m.kdGold = k9.k[L] > k9.d[L] && k9.k[L - 1] <= k9.d[L - 1]; m.kdDead = k9.k[L] < k9.d[L] && k9.k[L - 1] >= k9.d[L - 1];
  }
  m.rsi14 = rsi(p.c, 14);
  if (n >= 20 && m.ma20) {
    var sd = std(p.c.slice(n - 20)), up = m.ma20 + 2 * sd, dn = m.ma20 - 2 * sd;
    m.bbPos = up > dn ? (c - dn) / (up - dn) : null; m.bbWidth = (up - dn) / m.ma20 * 100;
  }
  // 附加資料（基本資料／千張大戶／籌碼／基本面），沒有就是 null
  var e = p.e || {};
  ["cap", "dt", "dts", "big", "bigChg", "holders", "holdersChg", "f5", "i5", "fDays", "iDays", "mg", "mgChg", "ss", "ssChg", "msr",
   "pe", "pb", "dy", "eps", "rev", "revYoY", "revMoM", "revCumYoY"].forEach(function (k) { m[k] = e[k] == null ? null : e[k]; });
  m.turnoverRate = e.sh ? p.v[L] / e.sh * 100 : null;  // 週轉率＝成交張數／發行張數
  // 顯示用觀察指標（2026-12-20 新增，先顯示不計分、不影響選股）：
  // cum6＝最近 6 個營業日累積漲跌幅（注意門檻 35%，2026-12-18 新制上市櫃統一）；
  // dtRatio＝當沖占比（上市：證交所當沖成交股數÷總成交股數；上櫃無個股資料＝null）
  m.cum6 = n >= 7 && p.c[L - 6] ? (c / p.c[L - 6] - 1) * 100 : null;
  m.dtRatio = e.dtVol != null && p.v[L] ? Math.min(100, e.dtVol / (p.v[L] * 1000) * 100) : null;
  m.rot = e.rot || null;  // 族群輪動觀察（2026-12-21，只顯示不計分）
  m.def5 = (n >= 13 && m.ma5 != null && Math.max.apply(null, p.h.slice(n - 3)) <= Math.max.apply(null, p.h.slice(n - 13, n - 3)) && c < m.ma5) || null;  // 三天未過高＋破五日線防守
  m.dtOk = m.dt == null ? true : m.dt;   // 可現股當沖；沒有附加資料時視為可以（與 Python 篩選一致）
  // 處置／注意（p.dispOn＝有處置追蹤資料；沒有記錄的股票就是 0 次／否）
  var ds = e.disp || {};
  if (p.dispOn || e.disp) {
    m.inDisp = ds.st === "in"; m.riskDisp = ds.st === "risk"; m.exitedDisp = ds.st === "exited";
    m.noticeToday = !!ds.today; m.noticeCons = ds.cons || 0; m.notice10 = ds.c10 || 0; m.notice30 = ds.c30 || 0;
    m.dispMin = ds.st === "in" ? ds.min : null;
  }
  m.disp = ds;
  return m;
}

// 壓力／支撐：近 look 根 K 線的轉折高低點（左右各 k 根都較低／較高），1.2% 內的合併成一個價位
// 隔日樞紐價位（收盤後用當日高低收計算）：P＝(高+低+收)/3，R1＝2P−低，S1＝2P−高，R2＝P+(高−低)，S2＝P−(高−低)
function pivots(p) {
  var n = p.c.length;
  if (!n) return null;
  var H = p.h[n - 1], L = p.l[n - 1], C = p.c[n - 1], P = (H + L + C) / 3;
  return {date: p.dates[n - 1], P: r2(P), R1: r2(2 * P - L), S1: r2(2 * P - H), R2: r2(P + (H - L)), S2: r2(P - (H - L))};
}
// 進場價之外最近的一個壓力（做多）／支撐（做空）：樞紐 R1/R2/S1/S2 與近 60 日轉折高低點一起比
function nearestLevel(pl, pv, lv, short) {
  if (!pl || !pl.entry) return null;
  var c = [];
  if (pv) c = short ? [["S1", pv.S1], ["S2", pv.S2]] : [["R1", pv.R1], ["R2", pv.R2]];
  (short ? lv.sup : lv.res).forEach(function (l) { c.push([short ? "支撐" : "壓力", l.price]); });
  c = c.filter(function (x) { return short ? x[1] < pl.entry * 0.995 : x[1] > pl.entry * 1.005; });
  c.sort(function (a, b) { return short ? b[1] - a[1] : a[1] - b[1]; });
  return c[0] || null;
}

function levels(p, look, k, tol) {
  look = look || 60; k = k || 3; tol = tol || 0.012;
  var n = p.c.length, c = p.c[n - 1], hi = [], lo = [], i, j;
  for (i = Math.max(k, n - look); i <= n - k - 1; i++) {
    var isH = true, isL = true;
    for (j = i - k; j <= i + k; j++) {
      if (j === i) continue;
      if (p.h[j] > p.h[i]) isH = false;
      if (p.l[j] < p.l[i]) isL = false;
    }
    if (isH) hi.push(p.h[i]);
    if (isL) lo.push(p.l[i]);
  }
  var cluster = function (arr) {
    arr = arr.slice().sort(function (a, b) { return a - b; });
    var out = [], g = null;
    arr.forEach(function (v) {
      if (g && v <= (g.sum / g.n) * (1 + tol)) { g.sum += v; g.n++; }
      else { g = {sum: v, n: 1}; out.push(g); }
    });
    return out.map(function (x) { return {price: r2(x.sum / x.n), n: x.n}; });
  };
  var res = cluster(hi).filter(function (l) { return l.price > c * 1.002; }).sort(function (a, b) { return a.price - b.price; }).slice(0, 3);
  var sup = cluster(lo).filter(function (l) { return l.price < c * 0.998; }).sort(function (a, b) { return b.price - a.price; }).slice(0, 3);
  return {res: res, sup: sup};
}

// ---------- 條件查詢 ----------
// g＝分類（新增條件面板依此分組）；src＝資料日期在 MARKET.asof 的哪個欄位
var GROUPS = [
  {g: "price", name: "價格", src: "k"},
  {g: "volume", name: "成交量", src: "k"},
  {g: "change", name: "漲跌幅", src: "k"},
  {g: "tech", name: "技術指標（均線／MACD／KD／乖離）", src: "k"},
  {g: "basic", name: "基本資料（股本／當沖）", src: "daytrade"},
  {g: "big", name: "千張大戶（集保股權分散）", src: "tdcc", note: "集保每週更新（週五資料）"},
  {g: "chip", name: "籌碼面（法人／資券）", src: "inst"},
  {g: "fund", name: "基本面（估值／營收／EPS）", src: "val"},
  {g: "disp", name: "處置／注意", src: "disp"},
  {g: "plan", name: "當沖試算", src: "k"}
];
var FIELDS = [
  {g: "price", k: "close", label: "收盤價", t: "num", u: "元"},
  {g: "price", k: "open", label: "開盤價", t: "num", u: "元"},
  {g: "price", k: "high", label: "最高價", t: "num", u: "元"},
  {g: "price", k: "low", label: "最低價", t: "num", u: "元"},
  {g: "price", k: "distHigh20", label: "距20日高點", t: "num", u: "%"},
  {g: "price", k: "distHigh60", label: "距60日高點", t: "num", u: "%"},
  {g: "price", k: "distLow60", label: "距60日低點", t: "num", u: "%"},
  {g: "price", k: "closePos", label: "收盤位置（0=最低、1=最高）", t: "num", u: ""},
  {g: "price", k: "breakout20", label: "突破前20日高點", t: "bool"},
  {g: "price", k: "boxWidth", label: "前10日收盤整理幅度（越小越像平台）", t: "num", u: "%"},
  {g: "price", k: "boxAbove", label: "收盤突破前10日高點", t: "bool"},
  {g: "price", k: "boxBreak", label: "突破平台整理區（整理幅度≤10%＋突破高點）", t: "bool"},
  {g: "price", k: "breakdown20", label: "跌破前20日低點", t: "bool"},
  {g: "volume", k: "vol", label: "成交量", t: "num", u: "張"},
  {g: "volume", k: "avgVol5", label: "前5日均量", t: "num", u: "張"},
  {g: "volume", k: "turnover", label: "成交金額", t: "num", u: "億"},
  {g: "volume", k: "volRatio", label: "量能倍數（對前5日均量）", t: "num", u: "倍"},
  {g: "volume", k: "volRatio20", label: "量能倍數（對前20日均量）", t: "num", u: "倍"},
  {g: "volume", k: "volUpDays", label: "連續量增天數", t: "num", u: "天"},
  {g: "volume", k: "turnoverRate", label: "週轉率", t: "num", u: "%"},
  {g: "change", k: "chg", label: "漲跌幅", t: "num", u: "%"},
  {g: "change", k: "gap", label: "開盤跳空", t: "num", u: "%"},
  {g: "change", k: "amp", label: "當日振幅", t: "num", u: "%"},
  {g: "change", k: "amp5", label: "前5日平均振幅", t: "num", u: "%"},
  {g: "change", k: "ret5", label: "5日漲幅", t: "num", u: "%"},
  {g: "change", k: "ret20", label: "20日漲幅", t: "num", u: "%"},
  {g: "change", k: "ret60", label: "60日漲幅", t: "num", u: "%"},
  {g: "change", k: "upDays", label: "連續上漲天數", t: "num", u: "天"},
  {g: "change", k: "downDays", label: "連續下跌天數", t: "num", u: "天"},
  {g: "change", k: "limitUp", label: "漲停", t: "bool"},
  {g: "change", k: "limitDown", label: "跌停", t: "bool"},
  {g: "tech", k: "aboveMa5", label: "收盤在5MA之上", t: "bool"},
  {g: "tech", k: "aboveMa10", label: "收盤在10MA之上", t: "bool"},
  {g: "tech", k: "aboveMa20", label: "收盤在20MA之上", t: "bool"},
  {g: "tech", k: "aboveMa60", label: "收盤在60MA之上", t: "bool"},
  {g: "tech", k: "bull", label: "多頭排列（5>10>20>60）", t: "bool"},
  {g: "tech", k: "bear", label: "空頭排列（5<10<20<60）", t: "bool"},
  {g: "tech", k: "bias5", label: "與5MA乖離", t: "num", u: "%"},
  {g: "tech", k: "bias10", label: "與10MA乖離", t: "num", u: "%"},
  {g: "tech", k: "bias20", label: "與20MA乖離", t: "num", u: "%"},
  {g: "tech", k: "bias60", label: "與60MA乖離", t: "num", u: "%"},
  {g: "tech", k: "macdGold", label: "MACD 黃金交叉（今日）", t: "bool"},
  {g: "tech", k: "macdDead", label: "MACD 死亡交叉（今日）", t: "bool"},
  {g: "tech", k: "macdAbove0", label: "DIF 在 0 軸之上", t: "bool"},
  {g: "tech", k: "macdDif", label: "MACD DIF", t: "num", u: ""},
  {g: "tech", k: "macdOsc", label: "MACD 柱狀體（DIF−MACD）", t: "num", u: ""},
  {g: "tech", k: "k9", label: "KD 的 K 值（9日）", t: "num", u: ""},
  {g: "tech", k: "d9", label: "KD 的 D 值（9日）", t: "num", u: ""},
  {g: "tech", k: "kdGold", label: "KD 黃金交叉（今日）", t: "bool"},
  {g: "tech", k: "kdDead", label: "KD 死亡交叉（今日）", t: "bool"},
  {g: "tech", k: "rsi14", label: "RSI（14日）", t: "num", u: ""},
  {g: "tech", k: "bbPos", label: "布林通道位置（0=下軌、1=上軌）", t: "num", u: ""},
  {g: "tech", k: "bbWidth", label: "布林通道寬度", t: "num", u: "%"},
  {g: "basic", k: "mkt", label: "市場", t: "select"},
  {g: "basic", k: "sec", label: "族群", t: "select"},
  {g: "basic", k: "cap", label: "股本", t: "num", u: "億"},
  {g: "basic", k: "dt", label: "可現股當沖", t: "bool"},
  {g: "basic", k: "dts", label: "暫停先賣後買當沖", t: "bool"},
  {g: "basic", k: "excluded", label: "處置／注意股", t: "bool"},
  {g: "big", k: "big", label: "千張大戶持股比例", t: "num", u: "%"},
  {g: "big", k: "bigChg", label: "千張大戶持股週增減", t: "num", u: "百分點"},
  {g: "big", k: "holders", label: "股東人數", t: "num", u: "人"},
  {g: "big", k: "holdersChg", label: "股東人數週增減", t: "num", u: "%"},
  {g: "chip", k: "foreign", label: "外資買賣超（最新日）", t: "num", u: "張"},
  {g: "chip", k: "trust", label: "投信買賣超（最新日）", t: "num", u: "張"},
  {g: "chip", k: "f5", label: "外資近5日買賣超", t: "num", u: "張"},
  {g: "chip", k: "i5", label: "投信近5日買賣超", t: "num", u: "張"},
  {g: "chip", k: "fDays", label: "外資連買天數（負＝連賣）", t: "num", u: "天"},
  {g: "chip", k: "iDays", label: "投信連買天數（負＝連賣）", t: "num", u: "天"},
  {g: "chip", k: "mg", label: "融資餘額", t: "num", u: "張"},
  {g: "chip", k: "mgChg", label: "融資增減", t: "num", u: "張"},
  {g: "chip", k: "ss", label: "融券餘額", t: "num", u: "張"},
  {g: "chip", k: "ssChg", label: "融券增減", t: "num", u: "張"},
  {g: "chip", k: "msr", label: "券資比", t: "num", u: "%"},
  {g: "fund", k: "pe", label: "本益比", t: "num", u: "倍"},
  {g: "fund", k: "pb", label: "股價淨值比", t: "num", u: "倍"},
  {g: "fund", k: "dy", label: "殖利率", t: "num", u: "%"},
  {g: "fund", k: "eps", label: "今年累計 EPS", t: "num", u: "元"},
  {g: "fund", k: "rev", label: "月營收", t: "num", u: "億"},
  {g: "fund", k: "revYoY", label: "月營收年增率", t: "num", u: "%"},
  {g: "fund", k: "revMoM", label: "月營收月增率", t: "num", u: "%"},
  {g: "fund", k: "revCumYoY", label: "累計營收年增率", t: "num", u: "%"},
  {g: "disp", k: "inDisp", label: "處置中（分盤撮合）", t: "bool"},
  {g: "disp", k: "riskDisp", label: "再被注意一次就處置（官方名單）", t: "bool"},
  {g: "disp", k: "noticeToday", label: "最近交易日被公布注意", t: "bool"},
  {g: "disp", k: "noticeCons", label: "連續注意天數", t: "num", u: "天"},
  {g: "disp", k: "notice10", label: "近10個交易日注意次數", t: "num", u: "次"},
  {g: "disp", k: "notice30", label: "近30個交易日注意次數", t: "num", u: "次"},
  {g: "disp", k: "cum6", label: "6日累積漲跌幅（注意門檻35%）", t: "num", u: "%"},
  {g: "basic", k: "dtRatio", label: "當沖占比（僅上市）", t: "num", u: "%"},
  {g: "disp", k: "exitedDisp", label: "近期剛出關（10天內）", t: "bool"},
  {g: "plan", k: "rr", label: "做多風報比（試算）", t: "num", u: ""},
  {g: "plan", k: "planOk", label: "做多試算達標（風報比）", t: "bool"},
  {g: "plan", k: "limGap", label: "進場離漲停距離", t: "num", u: "%"},
  {g: "plan", k: "dtOk", label: "可現股當沖（無資料視為可）", t: "bool"},
  {g: "plan", k: "rrShort", label: "做空風報比（試算）", t: "num", u: ""},
  {g: "plan", k: "planOkShort", label: "做空試算達標（風報比）", t: "bool"}
];
var FIELD_BY_KEY = {};
FIELDS.forEach(function (f) { FIELD_BY_KEY[f.k] = f; });

function matchRule(m, r) {
  var f = FIELD_BY_KEY[r.k], v = m[r.k];
  if (!f || v == null) return false;  // 沒有資料（例如附加資料還沒抓到）一律不符合
  if (f.t === "bool") return v === (r.val === true);
  if (f.t === "select") return r.op === "!=" ? v !== r.val : v === r.val;
  var a = Number(r.val), b = Number(r.val2);
  if (r.val === "" || r.val == null || !isFinite(a)) return false;   // 欄位清空/打錯：不要把 Number("")=0 當門檻
  if (r.op === ">=") return v >= a;
  if (r.op === "<=") return v <= a;
  if (r.op === "between") return r.val2 !== "" && r.val2 != null && isFinite(b) && v >= Math.min(a, b) && v <= Math.max(a, b);
  return false;
}
function matchAll(m, rules) { return rules.every(function (r) { return matchRule(m, r); }); }

function presets(crit, sc, lc) {
  sc = sc || {chg_max: -2, close_pos_max: 0.33};
  lc = lc || {chg_min: 2, close_pos_min: 0.67};
  return [
    {name: "今日候選規則", rules: [
      {k: "turnover", op: ">=", val: crit.turnover_min_yi}, {k: "volRatio", op: ">=", val: crit.vol_ratio_min},
      {k: "amp5", op: ">=", val: crit.amp5_min}, {k: "excluded", val: false}, {k: "dtOk", val: true}, {k: "limitDown", val: false},
      {k: "chg", op: ">=", val: lc.chg_min}, {k: "closePos", op: ">=", val: lc.close_pos_min},
      {k: "limGap", op: ">=", val: 2.04}, {k: "planOk", val: true}]},
    {name: "跌破支撐", rules: [
      {k: "turnover", op: ">=", val: 1}, {k: "volRatio", op: ">=", val: 2}, {k: "breakdown20", val: true}, {k: "excluded", val: false}]},
    {name: "空頭排列", rules: [
      {k: "turnover", op: ">=", val: 1}, {k: "bear", val: true}, {k: "aboveMa5", val: false}, {k: "excluded", val: false}]},
    {name: "外資投信同賣", rules: [
      {k: "foreign", op: "<=", val: -100}, {k: "trust", op: "<=", val: -100}, {k: "turnover", op: ">=", val: 1}, {k: "excluded", val: false}]},
    {name: "外資連買", rules: [
      {k: "fDays", op: ">=", val: 3}, {k: "turnover", op: ">=", val: 0.5}, {k: "excluded", val: false}]},
    {name: "突破平台整理", rules: [
      {k: "boxWidth", op: "<=", val: 10}, {k: "boxAbove", val: true}, {k: "volRatio", op: ">=", val: 1.5},
      {k: "turnover", op: ">=", val: 0.5}, {k: "excluded", val: false}]},
    {name: "爆量突破", rules: [
      {k: "turnover", op: ">=", val: 1}, {k: "volRatio", op: ">=", val: 2}, {k: "breakout20", val: true}, {k: "excluded", val: false}]},
    {name: "多頭排列", rules: [
      {k: "turnover", op: ">=", val: 1}, {k: "bull", val: true}, {k: "aboveMa5", val: true}, {k: "excluded", val: false}]},
    {name: "強勢連漲", rules: [
      {k: "turnover", op: ">=", val: 1}, {k: "upDays", op: ">=", val: 3}, {k: "ret5", op: ">=", val: 5}]},
    {name: "量縮整理", rules: [
      {k: "turnover", op: ">=", val: 1}, {k: "volRatio", op: "<=", val: 0.6}, {k: "amp5", op: "<=", val: 2.5}, {k: "aboveMa20", val: true}]},
    {name: "外資投信同買", rules: [
      {k: "foreign", op: ">=", val: 100}, {k: "trust", op: ">=", val: 100}, {k: "turnover", op: ">=", val: 1}, {k: "excluded", val: false}]},
    {name: "MACD翻多", rules: [
      {k: "turnover", op: ">=", val: 1}, {k: "macdGold", val: true}, {k: "aboveMa20", val: true}, {k: "excluded", val: false}]},
    {name: "KD低檔金叉", rules: [
      {k: "turnover", op: ">=", val: 1}, {k: "kdGold", val: true}, {k: "k9", op: "<=", val: 30}, {k: "excluded", val: false}]},
    {name: "大戶增持", rules: [
      {k: "turnover", op: ">=", val: 1}, {k: "bigChg", op: ">=", val: 0.5}, {k: "holdersChg", op: "<=", val: 0}, {k: "excluded", val: false}]},
    {name: "營收高成長", rules: [
      {k: "turnover", op: ">=", val: 1}, {k: "revYoY", op: ">=", val: 30}, {k: "revCumYoY", op: ">=", val: 20}, {k: "aboveMa20", val: true}]},
    {name: "低本益比高殖利率", rules: [
      {k: "turnover", op: ">=", val: 0.5}, {k: "pe", op: "between", val: 0, val2: 12}, {k: "dy", op: ">=", val: 5}]},
    {name: "當沖熱門", rules: [
      {k: "dt", val: true}, {k: "dts", val: false}, {k: "turnover", op: ">=", val: 5}, {k: "amp", op: ">=", val: 4}, {k: "excluded", val: false}]}
  ];
}

var DT = {sma: sma, tick: tick, roundDown: roundDown, roundUp: roundUp, prep: prep, plan: plan, planShort: planShort, metrics: metrics, amp5Of: amp5Of, levels: levels,
          FIELDS: FIELDS, GROUPS: GROUPS, FIELD_BY_KEY: FIELD_BY_KEY, macd: macd, kd: kd, rsi: rsi, ema: ema, matchRule: matchRule, matchAll: matchAll, presets: presets,
          MA_PERIODS: MA_PERIODS};
root.DT = DT;
if (typeof module !== "undefined" && module.exports) module.exports = DT;

// ====================== 以下為畫面（只在瀏覽器執行） ======================
if (typeof document === "undefined" || !document.getElementById("app")) return;

var MARKET = null, PICKS = null, LIVE = null, REVIEW = null, SIG = null, PERF = null, STOCKS = [], BY_CODE = {}, PICK_BY_CODE = {}, SHORT_BY_CODE = {};
var state = {tab: "picks", rules: [], sortKey: "turnover", sortDir: -1, text: "", picker: false, open: {}};

function h(tag, attrs) {
  var el = document.createElement(tag), i;
  for (var k in (attrs || {})) {
    var v = attrs[k];
    if (v === false || v == null) continue;
    if (k === "class") el.className = v;
    else if (k.indexOf("on") === 0) el[k] = v;
    else if (k === "value" || k === "selected" || k === "checked" || k === "disabled") el[k] = v;
    else el.setAttribute(k, v);
  }
  var add = function (ch) {
    if (ch == null || ch === false) return;
    if (Array.isArray(ch)) { ch.forEach(add); return; }
    el.appendChild(typeof ch === "object" ? ch : document.createTextNode(String(ch)));
  };
  for (i = 2; i < arguments.length; i++) add(arguments[i]);
  return el;
}
function f2(x) { return x == null ? "—" : Number(x).toFixed(2); }
function fp(x) { return x == null ? "—" : (x >= 0 ? "+" : "") + Number(x).toFixed(2) + "%"; }
function fi(x) { return x == null ? "—" : Math.round(x).toLocaleString(); }
function cls(x) { return x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : ""; }
function mktName(m) { return m === "TWSE" ? "上市" : m === "TPEX" ? "上櫃" : m; }
function md(d) { return d ? d.slice(5).replace("-", "/") : "—"; }
// 處置／注意狀態標籤
function dispBadge(m) {
  var d = (m && m.disp) || {}, out = [];
  if (d.st === "in") out.push(h("span", {class: "badge bad"}, "處置中" + (d.min ? " " + d.min + "分盤" : "") + (d.lv === 2 ? "（二次）" : "")));
  else if (d.st === "risk") out.push(h("span", {class: "badge"}, "再注意就處置" + (d.second ? "（二次）" : "")));
  else if (d.today) out.push(h("span", {class: "badge warn"}, "注意" + (d.cons > 1 ? " 連" + d.cons : "") + "｜10日" + d.c10 + "次"));
  else if (d.st === "exited") out.push(h("span", {class: "badge ok"}, md(d.end) + " 出關"));
  // 觀察標籤（先顯示不計分）：6日累積接近注意門檻 35%；當沖占比擁擠度
  if (m && m.cum6 != null && Math.abs(m.cum6) >= 28 && d.st !== "in")
    out.push(h("span", {class: "badge warn"}, "6日" + (m.cum6 >= 0 ? "+" : "") + Math.round(m.cum6) + "% 近注意門檻"));
  if (m && m.rot) out.push(h("span", {class: "badge ok"}, "🔄 族群輪動 量" + m.rot.vr + "x 漲停" + m.rot.lu));
  if (m && m.def5) out.push(h("span", {class: "badge warn"}, "🛡 三天未過高 破五日線"));
  if (m && m.dtRatio != null && m.dtRatio >= 60)
    out.push(h("span", {class: "badge" + (m.dtRatio >= 70 ? " bad" : " warn")},
      "當沖" + Math.round(m.dtRatio) + "%" + (m.dtRatio >= 70 ? " 極擁擠" : " 擁擠")));
  return out.length ? out : null;
}

// ---------- 圖示元件（2026-12-31 使用者要求：頁面文字太多，改用長條、價位尺、標籤） ----------
// 共同原則：紅＝價格往上、綠＝價格往下，旁邊一定有文字或符號，不只靠顏色；沒有資料畫虛線並寫「資料不足」，不畫成 0。
function pc1(v) { return Math.max(0, Math.min(100, v)).toFixed(1) + "%"; }
function sgp(v, d) { return v == null ? "—" : (v > 0 ? "+" : "") + (+v).toFixed(d == null ? 1 : d) + "%"; }
function tip(title, body, key) {   // 說明收在一列裡，點開才看全文；key 讓重新整理後只保留真的打開過的那一個
  return h("details", {class: "tip", "data-k": key || title, onclick: function (e) { e.stopPropagation(); }}, h("summary", {}, title), h("div", {class: "tipb"}, body));
}
function vtag(txt, c, t) { return h("span", {class: "vt " + (c || ""), title: t || null}, txt); }
function quoteOf(code) { var q = liveFresh() && LIVE.quotes && LIVE.quotes[code]; return q && q.p != null ? q : null; }
// 價位尺：停損－進場－目標－現價放在同一條線上。o: {code, now, nowLab, stop, lo, hi, marks:[{px,c,t}], label}
function priceScale(o) {
  var fix = [o.stop, o.lo, o.hi].concat((o.marks || []).map(function (m) { return m.px; })).filter(function (v) { return v != null; });
  if (fix.length < 2) return h("div", {class: "ps none"}, "價位資料不足");
  var a = Math.min.apply(null, fix), b = Math.max.apply(null, fix), pad = (b - a) * 0.08 || 1;
  a -= pad; b += pad;
  var X = function (v) { return (v - a) / (b - a) * 100; };
  var lo = o.lo != null ? o.lo : o.hi, hi = o.hi != null ? o.hi : o.lo, bar = h("div", {class: "psb"});
  if (lo != null) {
    bar.appendChild(h("i", {class: "zd", style: "left:0;width:" + pc1(X(lo))}));
    bar.appendChild(h("i", {class: "zu", style: "left:" + pc1(X(hi)) + ";right:0"}));
    bar.appendChild(h("i", {class: "ze", style: "left:" + pc1(X(lo)) + ";width:" + pc1(Math.max(1.2, X(hi) - X(lo)))}));
  }
  if (o.stop != null) bar.appendChild(h("i", {class: "mk stop", style: "left:" + pc1(X(o.stop))}));
  (o.marks || []).forEach(function (m) { if (m.px != null) bar.appendChild(h("i", {class: "mk " + (m.c || ""), style: "left:" + pc1(X(m.px))})); });
  var pin = h("i", {class: "now"}), bub = h("span", {class: "nowb"}), top = h("div", {class: "pst"}, bub);
  bar.appendChild(pin);
  var el = h("div", {class: "ps", role: "img", "data-ps": o.code || null}, top, bar);
  el._set = function (px, lab) {
    var has = px != null; pin.style.display = bub.style.display = has ? "" : "none";
    if (has) {
      var x = Math.max(0, Math.min(100, X(px)));
      pin.style.left = bub.style.left = x + "%"; bub.style.transform = "translateX(-" + x + "%)";
      bub.textContent = (px < a ? "◀ " : "") + lab + " " + px + (px > b ? " ▶" : "");
    }
    el.setAttribute("aria-label", (o.label || "價位") + "：停損 " + (o.stop == null ? "無" : o.stop) + "，進場 " + (lo === hi ? lo : lo + " 到 " + hi) +
      (o.marks || []).map(function (m) { return "，" + (m.t || "價位") + " " + m.px; }).join("") + (has ? "，" + lab + " " + px : "，沒有現價"));
  };
  el._set(o.now, o.nowLab || "收");
  return el;
}
function pxCells(list) {   // 價位尺下面的數字格：[圖示＋名稱, 數字, 小字, 顏色]
  return h("div", {class: "pxc" + (list.length > 4 ? " five" : ""), style: "grid-template-columns:repeat(" + list.length + ",minmax(0,1fr))"}, list.map(function (c) {
    return h("div", {}, h("div", {class: "tag"}, c[0]), h("b", {class: c[3] || ""}, c[1]), c[2] ? h("div", {class: "tag"}, c[2]) : null); }));
}
function winRow(lab, x, need, unit) {   // 一組績效一列：勝率長條（中線＝50%）＋平均報酬＋筆數
  var n = x && x.n || 0, avg = x && (x.avgPct != null ? x.avgPct : x.avg), win = x && (x.winRate != null ? x.winRate : x.win), few = need && n < need;
  return h("div", {class: "wr" + (few ? " few" : "")}, h("span", {class: "wl"}, lab),
    n && win != null ? h("span", {class: "wt", role: "img", "aria-label": "勝率 " + win + "%"}, h("i", {style: "width:" + pc1(win)}), h("em", {}, win + "%")) : h("span", {class: "wt nd"}, h("em", {}, n ? "沒有勝率" : "還沒有資料")),
    h("b", {class: n ? cls(avg) : ""}, n ? fp(avg) : "—"), h("span", {class: "tag"}, n ? (n >= 10000 ? (n / 10000).toFixed(1) + " 萬" : n) + (unit || " 筆") : ""));
}
function winHead(lab, a) { return h("div", {class: "wr hd tag"}, h("span", {}, lab || ""), h("span", {}, "勝率（中線 50%）"), h("span", {}, a || "平均"), h("span", {}, "")); }
function progBar(n, need, unit) {   // 樣本累積進度
  var ok = n >= need;
  return h("div", {class: "pg" + (ok ? " ok" : ""), role: "img", "aria-label": "累積 " + n + "，需要 " + need}, h("span", {}, h("i", {style: "width:" + pc1(n / need * 100)})), h("em", {}, (ok ? "✅ " : "") + n + "/" + need + (unit || "")));
}
function divRow(lab, v, mx, txt, c) {   // 正負長條，中間是 0
  if (v == null) return h("div", {class: "dv"}, h("span", {class: "wl"}, lab), h("span", {class: "dt nd"}), h("span", {class: "dn tag"}, "資料不足"));
  var w = Math.min(50, Math.abs(v) / (mx || 1) * 50), k = c == null ? cls(v) : c;
  return h("div", {class: "dv"}, h("span", {class: "wl"}, lab), h("span", {class: "dt"}, v ? h("i", {class: k, style: (v > 0 ? "left:50%" : "right:50%") + ";width:" + pc1(Math.max(1.5, w))}) : null),
    h("span", {class: "dn"}, h("b", {class: k}, txt == null ? sgp(v, 2) : txt)));
}
function checkDots(checks) {
  return h("span", {class: "cd", role: "img", "aria-label": "通過 " + checks.filter(function (c) { return c[1]; }).length + " 項，共 " + checks.length + " 項"},
    checks.map(function (c) { return h("i", {class: c[1] ? "y" : "", title: (c[1] ? "通過：" : "未過：") + c[0]}); }));
}
function upDown(up, dn, flat, extra) {   // 漲跌家數長條
  var t = (up + dn + (flat || 0)) || 1;
  return h("div", {class: "ud"}, h("b", {class: "up"}, "▲" + up), h("span", {class: "sbar"}, h("i", {class: "u", style: "width:" + up / t * 100 + "%"}), h("i", {class: "f", style: "width:" + (flat || 0) / t * 100 + "%"}), h("i", {class: "d", style: "width:" + dn / t * 100 + "%"})),
    h("b", {class: "down"}, "▼" + dn), extra ? h("span", {class: "tag"}, extra) : null);
}
function dayRange(q, yHigh) {   // 今天高低之間，現在在哪裡
  if (!q || q.h == null || q.l == null || !(q.h > q.l)) return null;
  var X = function (v) { return pc1((v - q.l) / (q.h - q.l) * 100); };
  return h("div", {class: "dr", role: "img", "aria-label": "今天低 " + q.l + "，高 " + q.h + "，現在 " + q.p}, h("span", {class: "tag"}, "低 " + q.l),
    h("span", {class: "drb"}, q.vwap && q.vwap > q.l && q.vwap < q.h ? h("i", {class: "vw", style: "left:" + X(q.vwap), title: "均價 " + q.vwap}) : null,
      yHigh != null && yHigh > q.l && yHigh < q.h ? h("i", {class: "yh", style: "left:" + X(yHigh), title: "昨高 " + yHigh}) : null, h("i", {class: "pn", style: "left:" + X(q.p)})), h("span", {class: "tag"}, "高 " + q.h));
}
function outcomeBar(t, s, n) {   // 先到目標／先停損／都沒到
  var sg = function (v, bg, lab, fg) { return v ? h("span", {style: "width:" + v + "%;background:" + bg + ";color:" + fg, title: lab + " " + v + "%"}, v >= 9 ? Math.round(v) + "%" : "") : null; };
  return h("div", {}, h("div", {style: "display:flex;height:20px;border-radius:6px;overflow:hidden;font-size:12px;font-weight:700;line-height:20px;text-align:center", role: "img", "aria-label": "先到目標 " + t + "%，先停損 " + s + "%，都沒到 " + n + "%"},
      sg(t, "#0b7285", "先到目標", "#fff"), sg(n, "var(--chip)", "都沒到", "var(--fg)"), sg(s, "#c2570c", "先停損", "#fff")),
    h("div", {class: "tag"}, "🏁 先到目標 " + t + "%　－ 都沒到 " + n + "%　🛑 先停損 " + s + "%"));
}
function critOf() {
  var c = MARKET.criteria;
  return {avg_days: c.avg_days, limit_down_pct: c.limit_down_pct, vol_ratio_min: c.vol_ratio_min,
          amp5_min: c.amp5_min, turnover_min_yi: c.turnover_min / 1e8};
}

var stocksLoaded = false, stocksLoading = null, extraLoaded = false;
function buildStocks(list) {
  var crit = critOf(), skipped = 0;
  (list || []).forEach(function (st) {
    try {   // 單檔資料壞了就跳過那一檔，不要讓全站停在「載入中…」
      var p = prep(st, MARKET.dates, !!MARKET.disp);
      if (p.c.length < 2) return;
      var m = metrics(p, crit, MARKET.price, MARKET.short, MARKET.long);
      STOCKS.push({p: p, m: m}); BY_CODE[p.code] = STOCKS[STOCKS.length - 1];
    } catch (e) { skipped++; if (window.console) console.warn("跳過一檔資料異常的股票", st && st.code, e); }
  });
  if (skipped && window.console) console.warn("共有 " + skipped + " 檔股票資料異常被跳過");
  stocksLoaded = true;
}
// 個股歷史（data/stocks.json，約 2MB）延遲載入：首屏先畫今日候選，載完再補齊查詢/篩選/波段等頁
function loadStocks() {
  if (stocksLoaded) return Promise.resolve(true);
  if (stocksLoading) return stocksLoading;
  stocksLoading = fetch("data/stocks.json", {cache: "no-cache"}).then(function (r) { return r.ok ? r.json() : null; })
    .then(function (j) {
      if (j && Array.isArray(j.stocks)) { buildStocks(j.stocks); render(true); if (!overlay) openFromHash(); return true; }   // #s=2330 這種連結要等個股資料到了才打得開
      return false;
    }).catch(function () { return false; });
  return stocksLoading;
}
// 檢討/訊號/績效延遲載入（進對應子頁或閒置時）
function loadExtra() {
  if (extraLoaded) return;
  extraLoaded = true;
  [["data/review.json", "REVIEW"], ["data/signals.json", "SIG"], ["data/perf.json", "PERF"]].forEach(function (pair) {
    fetch(pair[0], {cache: "no-cache"}).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) { if (j) { window[pair[1]] = j; if (pair[1] === "REVIEW") REVIEW = j; if (pair[1] === "SIG") SIG = j; if (pair[1] === "PERF") PERF = j; render(true); } })
      .catch(function () {});
  });
}
async function init() {
  var app = document.getElementById("app");
  try {
    var res = await Promise.all([fetch("data/market.json", {cache: "no-cache"}),
                                 fetch("picks.json", {cache: "no-cache"}).catch(function () { return null; }),
                                 fetch("data/live_events.json", {cache: "no-cache"}).catch(function () { return null; })]);
    if (!res[0].ok) throw new Error("data/market.json HTTP " + res[0].status);
    MARKET = await res[0].json();
    try { PICKS = res[1] && res[1].ok ? await res[1].json() : null; } catch (e) { PICKS = null; }   // picks 壞了只影響候選頁，不要拖垮全站
    try { LIVE = res[2] && res[2].ok ? await res[2].json() : null; } catch (e) { LIVE = null; }
  } catch (e) {
    app.textContent = "資料載入失敗：" + e.message + "。請到 GitHub Actions 執行 backfill 或 snapshot 產生資料。";
    return;
  }
  if (!MARKET || !Array.isArray(MARKET.dates) || !MARKET.criteria || !MARKET.price || !MARKET.short) {
    app.textContent = "資料格式不完整（market.json 缺少必要欄位）。請到 GitHub Actions 重新執行 snapshot 產生資料。";
    return;
  }
  if (PICKS) { PICKS.picks = Array.isArray(PICKS.picks) ? PICKS.picks : []; PICKS.shorts = Array.isArray(PICKS.shorts) ? PICKS.shorts : []; }
  if (Array.isArray(MARKET.stocks)) buildStocks(MARKET.stocks);   // 舊版 market.json 相容
  if (PICKS && PICKS.picks) PICKS.picks.forEach(function (x) { PICK_BY_CODE[x.symbol] = x; });
  if (PICKS && PICKS.shorts) PICKS.shorts.forEach(function (x) { SHORT_BY_CODE[x.symbol] = x; });
  try { var saved = JSON.parse(localStorage.getItem("dt_rules2") || "null"); if (saved && saved.length) state.rules = saved; } catch (e) {}
  try { state.rules = state.rules.filter(function (r) { return FIELD_BY_KEY[r.k]; }); } catch (e) { state.rules = []; }
  var hs = (location.hash || "").replace("#", "");
  if (hs === "query" || hs === "disp" || hs === "search" || hs === "ov" || hs === "inst" || hs === "outlook") state.tab = hs;
  render();
  openFromHash();
  window.addEventListener("hashchange", openFromHash);
  startLivePoll();
  window.addEventListener("resize", function () { if (overlay) redrawChart(); });
  // 首屏畫完後閒置再載個股歷史與檢討/訊號/績效，不擋候選頁
  var idle = window.requestIdleCallback || function (fn) { setTimeout(fn, 1200); };
  idle(function () { loadStocks(); loadExtra(); });
}

// 頁內分頁按鈕：每頁的子分頁記在這台裝置，下次打開停在同一個
function subNav(tab, box, opts) {
  var key = "dt_sub_" + tab, cur = (state.sub || {})[tab];
  if (!cur) { try { cur = localStorage.getItem(key); } catch (e) {} }
  if (!opts.some(function (o) { return o[0] === cur; })) cur = opts[0][0];
  state.sub = state.sub || {}; state.sub[tab] = cur;
  box.appendChild(h("div", {class: "subnav"}, opts.map(function (o) {
    return h("button", {class: o[0] === cur ? "on" : "", onclick: function () {
      state.sub = state.sub || {}; state.sub[tab] = o[0];
      try { localStorage.setItem(key, o[0]); } catch (e) {}
      render(); window.scrollTo(0, 0);
    }}, o[1]); })));
  return function (k) { return k === cur; };
}
window.__dtRender = render;   // sweep 偵測用
function render(keep) {
  var app = document.getElementById("app");
  var keepY = keep ? window.scrollY : 0, openKeys = {};
  var keyOf = function (sm) { return sm.parentNode.getAttribute("data-k") || sm.textContent.trim().slice(0, 40); };
  if (keep) app.querySelectorAll("details[open] > summary").forEach(function (sm) { openKeys[keyOf(sm)] = 1; });
  app.innerHTML = "";
  if (!stocksLoaded && state.tab !== "picks" && state.tab !== "outlook") loadStocks();
  var view = {picks: renderPicks, ov: renderOverview, outlook: renderOutlook, inst: renderInst, query: renderQuery, search: renderSearch, disp: renderDisp}[state.tab] || renderPicks;
  app.appendChild(view());
  app.appendChild(bottomNav());
  app.appendChild(h("details", {class: "grp foot"}, h("summary", {}, h("span", {class: "gname"}, "⚙️ 外觀・資料來源・偵錯")),
    h("div", {style: "padding:2px 12px 10px"}, themeBar(), h("div", {class: "sh"}, h("span", {class: "note"}, "字的大小"), zoomCtl()), sourceLine(), debugBar())));
  app.appendChild(h("p", {class: "note", style: "text-align:center;font-size:12px"}, "僅依公開資料與固定規則計算，不是投資建議。"));
  if (LIVE && LIVE.index && indexFresh()) applyLiveIndex(LIVE.index);
  if (LIVE && LIVE.quotes) applyLiveQuotes(LIVE.quotes);   // 重畫後馬上補回現價和漲跌家數，不要等下一次輪詢
  app.querySelectorAll(".subnav").forEach(function (n) {   // 選中的分頁鈕捲到看得到的地方
    var b = n.querySelector(".on"); if (b) n.scrollLeft = b.offsetLeft - (n.clientWidth - b.offsetWidth) / 2;
  });
  if (keep) {   // 非同步資料載入重繪：保留捲動位置與展開狀態（稽核修復）
    app.querySelectorAll("details > summary").forEach(function (sm) {
      if (openKeys[keyOf(sm)]) sm.parentNode.open = true;
    });
    window.scrollTo(0, keepY);
  }
}

// 外觀：跟隨系統／淺色／深色（存在這台裝置）
function themeBar() {
  var cur = "auto";
  try { cur = localStorage.getItem("dt_theme") || "auto"; } catch (e) {}
  return h("div", {class: "seg2", style: "max-width:320px"}, [["auto", "跟隨系統"], ["light", "淺色"], ["dark", "深色"]].map(function (o) {
    return h("button", {class: o[0] === cur ? "on" : "", onclick: function () {
      try { if (o[0] === "auto") localStorage.removeItem("dt_theme"); else localStorage.setItem("dt_theme", o[0]); } catch (e) {}
      if (o[0] === "auto") document.documentElement.removeAttribute("data-theme"); else document.documentElement.setAttribute("data-theme", o[0]);
      render();
    }}, o[1]);
  }));
}

// ---------- 盤中即時更新（指數＋台指期） ----------
// 來源：即時監控寫的 live_events.json（每 20 秒輪詢；檔案由 Actions 約每 1 分鐘推送；分頁在背景時不抓）。
// （證交所 MIS 不允許跨域，瀏覽器無法直連）
var liveTimer = null;

function liveFresh() {
  // 過期資料防護：live_events 不是今天（台北）就不套用即時價，避免顯示舊收盤誤導
  if (!LIVE || !LIVE.date) return false;
  var today = new Date().toLocaleDateString("en-CA", {timeZone: "Asia/Taipei"});
  return LIVE.date === today;
}
// 夜盤跨過午夜後，檔案日期還是前一天（那一晚的交易日）；05:10 前台指期照樣更新
function indexFresh() {
  if (liveFresh()) return true;
  var f = LIVE && LIVE.index && LIVE.index.fut;
  if (!LIVE || !LIVE.date || !f || f.sess !== "night") return false;
  var t = new Date().toLocaleString("sv-SE", {timeZone: "Asia/Taipei"}), y = new Date(LIVE.date + "T00:00:00Z");
  y.setUTCDate(y.getUTCDate() + 1);
  return t.slice(0, 10) === y.toISOString().slice(0, 10) && t.slice(11, 16) < "05:10";
}
// 列表用的報價：監控停擺、收盤資料比它新的時候不用，免得把舊價當成現價
function listQuote(code) {
  if (!LIVE || !LIVE.quotes || (MARKET.dataDate && LIVE.date < MARKET.dataDate)) return null;
  var q = LIVE.quotes[code]; return q && q.p != null ? q : null;
}
// 報價當天「之前」有幾根日 K：盤後更新後日 K 已含當天，昨高和 5 日均量要往前算
function barsBefore(p, day) { var n = p.dates.length; while (n && p.dates[n - 1] >= day) n--; return n; }
// 正在看盤中名單時，新訊號進來就重畫；開著個股頁或正在選條件時不動
function liveListOpen() {
  var a = document.activeElement, sub = state.sub || {};
  if (overlay || (a && /^(INPUT|SELECT)$/.test(a.tagName))) return false;
  return state.tab === "picks" && sub.picks === "intra" || state.tab === "ov" && sub.ov === "live";
}
function applyLiveQuotes(qs) {
  if (!liveFresh()) return;
  var lb = document.getElementById("live-breadth");
  if (lb) {
    var up = 0, dn = 0, fl = 0, lu = 0, ld = 0, t = "";
    Object.keys(qs).forEach(function (c) {
      var q = qs[c]; if (q.chg == null) return;
      if (q.chg > 0) up++; else if (q.chg < 0) dn++; else fl++;
      if (q.chg >= 9.5) lu++; if (q.chg <= -9.5) ld++;
      if (q.t > t) t = q.t;
    });
    lb.textContent = "";
    lb.appendChild(upDown(up, dn, fl, "漲停 " + lu + "・跌停 " + ld + (t ? "・" + t.slice(0, 5) : "")));
    lb.title = "盤中即時，只算收錄清單";
  }
  document.querySelectorAll("[data-ps]").forEach(function (el) { var q = qs[el.getAttribute("data-ps")]; if (q && q.p != null && el._set) el._set(+Number(q.p).toFixed(2), "現價"); });
  document.querySelectorAll("[data-lv]").forEach(function (el) {
    var q = qs[el.getAttribute("data-lv")], on = q && q.p != null && q.vwap; el.style.display = on ? "" : "none";
    if (on) { el.textContent = q.p >= q.vwap ? "▲ 在均價上" : "▼ 在均價下"; el.className = "vt " + (q.p >= q.vwap ? "up" : "down"); el.title = "均價 " + f2(q.vwap); }
  });
  document.querySelectorAll("[data-lq]").forEach(function (el) {
    var q = qs[el.getAttribute("data-lq")];
    if (!q || q.p == null) return;
    el.textContent = "即時 " + f2(q.p) + " " + (q.chg > 0 ? "+" : "") + f2(q.chg) + "%" +
      (q.vwap ? "・均價" + (q.p >= q.vwap ? "上" : "下") + " " + f2(q.vwap) : "");
    el.className = "lq " + (q.chg > 0 ? "up" : q.chg < 0 ? "down" : "");
  });
  document.querySelectorAll("[data-lp]").forEach(function (el) {
    var q = qs[el.getAttribute("data-lp")];
    if (!q || q.p == null) return;
    el.textContent = f2(q.p); el.className = q.chg > 0 ? "up" : q.chg < 0 ? "down" : "";
  });
  document.querySelectorAll("[data-lc]").forEach(function (el) {
    var q = qs[el.getAttribute("data-lc")];
    if (!q || q.p == null) return;
    el.textContent = (q.chg > 0 ? "+" : "") + q.chg + "%"; el.className = (q.chg > 0 ? "up" : q.chg < 0 ? "down" : "") + " small";
  });
  checkAlerts(qs);
}
function lqSpan(code) { return h("span", {"data-lq": code, class: "lq"}, ""); }
// 輪詢間隔（毫秒）：台北平日 08:00–14:00 與夜盤 15:00–隔天 05:05 用 20 秒，其餘 5 分鐘
function livePollMs(day, mins) {   // day: 0=週日…6=週六，mins: 當日分鐘數
  var weekday = day >= 1 && day <= 5;
  if (weekday && mins >= 480 && mins < 840) return 20000;
  if (weekday && mins >= 900) return 20000;              // 夜盤第一段起（週一至五 15:00 後）
  if (day >= 2 && day <= 6 && mins < 305) return 20000;  // 夜盤延續到隔天 05:05（週二至六凌晨）
  return 300000;
}
function livePollNowMs() {
  var parts = new Intl.DateTimeFormat("en-US", {timeZone: "Asia/Taipei", weekday: "short", hour: "2-digit", minute: "2-digit", hour12: false}).formatToParts(new Date());
  var wd = {Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6}, day = 0, mins = 0;
  parts.forEach(function (p) {
    if (p.type === "weekday") day = wd[p.value];
    if (p.type === "hour") mins += (+p.value % 24) * 60;
    if (p.type === "minute") mins += +p.value;
  });
  return livePollMs(day, mins);
}
function startLivePoll() {
  if (liveTimer) return;
  var tick = function () {
    liveTimer = setTimeout(tick, livePollNowMs());
    if (document.hidden) return;
    fetch("data/live_events.json", {cache: "no-cache"}).then(function (r) { return r.ok ? r.json() : null; })
      .then(function (j) {
        if (!j) return;
        var old = LIVE, ts = function (x) { return x && x.index && x.index.ts; };
        LIVE = j;
        if (ts(old) !== ts(j) && liveListOpen()) { render(true); return; }
        if (j.index && indexFresh()) applyLiveIndex(j.index);
        if (j.quotes) applyLiveQuotes(j.quotes);
      }).catch(function () {});
  };
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) { clearTimeout(liveTimer); liveTimer = null; tick(); }
  });
  tick();
}
function setLiveTile(k, z, y, t) {
  // 用指數自己的時間判斷收盤（夜盤監控仍會更新檔案時間，不能拿來當「即時」）
  t = t && t >= "13:33" ? "收盤" : "即時 " + (t || "");   // 指數正式收盤約 13:33 公布
  var chg = (z / y - 1) * 100, v = document.getElementById("lv-" + k + "-v"), s = document.getElementById("lv-" + k + "-s");
  if (v) v.textContent = k === "twse" ? fi(z) : f2(z);
  if (s) { s.textContent = (chg >= 0 ? "▲ " : "▼ ") + fp(chg) + "（" + t + "）"; s.className = "small " + cls(chg); }
  var hd = document.getElementById("lv-" + k + "-h");
  if (hd) { hd.textContent = fmt2c(z) + " " + (chg >= 0 ? "▲ " : "▼ ") + fmt2c(Math.abs(z - y)) + "（" + fp(chg) + "）"; hd.className = "chv " + cls(chg); }
  var ts = document.getElementById("lv-ts");
  if (ts) ts.textContent = t;
}
var reboundShown = 0;
function applyLiveIndex(ix) {
  if (!ix) return;
  if (ix.rebound && ix.rebound.level > reboundShown) {
    reboundShown = ix.rebound.level;
    alertBanner("📈 盤中反彈訊號（" + ix.rebound.name + "）：自低點反彈 +" + ix.rebound.bounce + "%、已收復跌幅 " + ix.rebound.recover + "%");
  }
  if (ix.twse && ix.twse.z) setLiveTile("twse", ix.twse.z, ix.twse.y, (ix.twse.t || ix.ts || "").slice(0, 5));
  if (ix.tpex && ix.tpex.z) setLiveTile("tpex", ix.tpex.z, ix.tpex.y, (ix.tpex.t || ix.ts || "").slice(0, 5));
  var f = ix.fut, v = document.getElementById("lv-fut-v"), box = document.getElementById("lv-fut-chart");
  if (f && v) {
    if (f.diff == null && f.last && f.ref) { f.diff = f.last - f.ref; f.rate = f.diff / f.ref * 100; }
    v.textContent = fi(f.last) + " " + (f.diff >= 0 ? "▲ " : "▼ ") + fi(Math.abs(f.diff)) + "（" + fp(f.rate) + "）";
    v.className = "chv " + cls(f.diff);
    var lab = document.getElementById("lv-fut-label");
    if (lab) lab.textContent = "台指期" + (f.sess === "night" ? "（夜盤）" : "（日盤）");
    var tm = document.getElementById("lv-fut-time");
    if (tm) tm.textContent = " 即時 " + (ix.ts || "");
    if (box && f.ticks && f.ticks.length) { box.innerHTML = ""; box.appendChild(futChartNode(f)); }
    var note = document.getElementById("lv-fut-note");
    if (note) note.textContent = "近月合約 " + (f.name || "") + "；即時更新 " + (ix.ts || "") + "（即時監控供應，約每 1 分鐘）。";
  }
}
// 頁面最下方的資料來源
// ---------- 偵錯包：一鍵下載（各步驟除錯紀錄＋網站資料狀態＋瀏覽器錯誤），有問題時傳給 Claude 分析 ----------
var JS_ERRORS = [];
window.addEventListener("error", function (e) { JS_ERRORS.push({t: new Date().toISOString(), msg: String(e.message || e), src: e.filename, line: e.lineno}); if (JS_ERRORS.length > 50) JS_ERRORS.shift(); });
window.addEventListener("unhandledrejection", function (e) { JS_ERRORS.push({t: new Date().toISOString(), msg: "promise: " + String(e.reason && e.reason.message || e.reason)}); });
var DEBUG_RUNS = ["live", "afternoon", "screen", "snapshot", "extra", "overnight", "futnight", "diagnose"];

function trimRun(d) {
  // 回補類報告很大（上千個步驟）：只留摘要與有問題的步驟
  if (!d || !Array.isArray(d.steps) || d.steps.length <= 80) return d;
  var bad = d.steps.filter(function (s) { return s.status !== "ok" || (s.warnings || []).length; });
  return Object.assign({}, d, {steps: bad.slice(0, 80), stepsTotal: d.steps.length, stepsTrimmed: true});
}

async function debugBundle(btn) {
  var old = btn.textContent;
  btn.textContent = "打包中…"; btn.disabled = true;
  try {
    var runs = {};
    await Promise.all(DEBUG_RUNS.map(async function (n) {
      try { var r = await fetch("debug-" + n + ".json", {cache: "no-cache"}); runs[n] = r.ok ? trimRun(await r.json()) : {missing: r.status}; }
      catch (e) { runs[n] = {error: String(e)}; }
    }));
    var cnt = function (arr, key) { var o = {}; (arr || []).forEach(function (x) { o[x[key]] = (o[x[key]] || 0) + 1; }); return o; };
    var L = LIVE || {};
    var pack = {
      kind: "gongbei-debug-bundle", createdAt: new Date().toISOString(),
      page: {url: location.href, app: (document.querySelector('script[src^="app.js"]') || {}).src || null, tab: state.tab,
             ua: navigator.userAgent, screen: screen.width + "x" + screen.height + "@" + (window.devicePixelRatio || 1),
             theme: document.documentElement.getAttribute("data-theme") || "auto", online: navigator.onLine},
      jsErrors: JS_ERRORS,
      market: MARKET ? {updated: MARKET.updated, dataDate: MARKET.dataDate, days: (MARKET.dates || []).length, stocks: STOCKS.length,
                        loaded: STOCKS.length, asof: MARKET.asof, dispDate: MARKET.dispDate} : null,
      picks: PICKS ? {tradeDate: PICKS.tradeDate, generatedAt: PICKS.generatedAt, picks: (PICKS.picks || []).map(function (x) { return x.symbol; }),
                      gap: PICKS.gap ? {rules: PICKS.gap.rules, regime: PICKS.gap.regime, universe: (PICKS.gap.universe || []).length} : null} : null,
      live: LIVE ? {date: L.date, ts: L.index && L.index.ts, events: (L.events || []).length, byType: cnt(L.events, "type"),
                    quotes: Object.keys(L.quotes || {}).length, twse: L.index && L.index.twse, fut: L.index && L.index.fut && {last: L.index.fut.last, sess: L.index.fut.sess, ticks: (L.index.fut.ticks || []).length}} : null,
      review: REVIEW ? (REVIEW.days || []).slice(0, 10).map(function (d) { return {date: d.date, provisional: !!d.provisional, gapMode: d.gapMode, regime: d.regime && d.regime.label, sum: d.sum}; }) : null,
      signals: SIG ? {from: SIG.from, to: SIG.to, days: SIG.days, groups: (SIG.groups || []).map(function (g) { return {kind: g.kind, side: g.side, all: g.all}; })} : null,
      runs: runs
    };
    var blob = new Blob([JSON.stringify(pack, null, 1)], {type: "application/json"});
    var a = document.createElement("a"), ts = new Date();
    var pad = function (n) { return (n < 10 ? "0" : "") + n; };
    a.href = URL.createObjectURL(blob);
    a.download = "debug-" + ts.getFullYear() + pad(ts.getMonth() + 1) + pad(ts.getDate()) + "-" + pad(ts.getHours()) + pad(ts.getMinutes()) + ".json";
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 5000);
    btn.textContent = "✅ 已下載（" + Math.round(blob.size / 1024) + " KB）";
  } catch (e) {
    btn.textContent = "打包失敗：" + e.message;
  }
  setTimeout(function () { btn.textContent = old; btn.disabled = false; }, 4000);
}

function debugBar() {
  return h("p", {class: "note"}, h("button", {class: "btn", onclick: function (ev) { debugBundle(ev.currentTarget); }}, "🧰 下載偵錯包"),
    " 網站或通知有問題時下載，傳給 Claude 分析（只含公開的執行紀錄與資料狀態，沒有個人資料）。");
}

function sourceLine() {
  var A = MARKET.asof || {}, parts = [["行情", MARKET.dataDate], ["法人", A.inst], ["融資", A.margin], ["本益比", A.val],
    ["營收", A.revenue], ["EPS", A.eps], ["千張大戶", A.tdcc], ["處置／注意", MARKET.dispDate]];
  var ov = MARKET.ov && MARKET.ov.idx && MARKET.ov.idx.TWSE;
  if (ov && ov.length) parts.splice(1, 0, ["大盤", ov[ov.length - 1][0]]);
  var link = function (t, u) { return h("a", {href: u, target: "_blank", rel: "noopener"}, t); };
  return h("p", {class: "src"}, "資料來源：", link("臺灣證券交易所", "https://www.twse.com.tw/"), "、",
    link("證券櫃檯買賣中心", "https://www.tpex.org.tw/"), "、", link("臺灣集中保管結算所", "https://www.tdcc.com.tw/"),
    "（公開資料）。資料日：" + parts.filter(function (x) { return x[1]; }).map(function (x) {
      return x[0] + " " + (x[1].length === 10 ? md(x[1]) : x[1]); }).join("、") + "。");
}

// ---------- 下方導覽列 ----------
var ICONS = {  // 線條圖示（24x24）
  picks: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
  ov: "M3 3h7v7H3zM14 3h7v7h-7zM14 14h7v7h-7zM3 14h7v7H3z",
  inst: "M3 21h18M5 21v-9M10 21v-9M14 21v-9M19 21v-9M2 10l10-7 10 7z",
  query: "M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6",
  search: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM21 21l-4.35-4.35",
  disp: "M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0zM12 9v4M12 17h.01",
  outlook: "M3 17l5-6 4 3 6-8M14 6h4v4"
};
function icon(name) {
  var ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), path = document.createElementNS(ns, "path");
  svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("class", "ico");
  path.setAttribute("d", ICONS[name]); svg.appendChild(path);
  return svg;
}
function goTab(t) {
  state.tab = t;
  try { history.replaceState(null, "", t === "picks" ? location.pathname : "#" + t); } catch (e) {}
  render(); window.scrollTo(0, 0);
  if (t === "search") setTimeout(function () { var el = document.getElementById("q"); if (el) el.focus(); }, 0);
}
function goPicksSub(k) {   // 直接到「選股」裡的某個分頁
  state.sub = state.sub || {}; state.sub.picks = k;
  try { localStorage.setItem("dt_sub_picks", k); } catch (e) {}
  goTab("picks");
}
function bottomNav() {
  // 紅點＝還沒看過的「新進處置」檔數；打開處置頁後就算看過，紅點消失，有新的股票進處置才會再亮
  var seen = lsGet("dt_disp_seen"), act = MARKET.disp ? (MARKET.disp.active || []).map(function (d) { return d.code + "@" + d.start; }) : [];
  if (state.tab === "disp") { lsSet("dt_disp_seen", act); seen = act; }
  var nd = act.filter(function (k) { return seen.indexOf(k) < 0; }).length;
  return h("nav", {class: "bnav"}, [["picks", "選股"], ["outlook", "大盤預估"], ["query", "篩選"], ["search", "查詢"], ["inst", "法人"], ["disp", "處置"], ["ov", "盤後總覽"]].map(function (x) {
    var on = state.tab === x[0];
    return h("button", {class: on ? "on" : "", "aria-current": on ? "page" : null, onclick: function () { goTab(x[0]); }},
      icon(x[0]), h("span", {}, x[1]), x[0] === "disp" && nd ? h("i", {class: "dot"}, nd) : null);
  }));
}


// ---------- 總覽（大盤、資金、籌碼） ----------
function fmt1(x) { return x == null ? "—" : Number(x).toLocaleString(undefined, {minimumFractionDigits: 1, maximumFractionDigits: 1}); }
function sgn1(x, u) { return x == null ? "—" : (x > 0 ? "+" : "") + fmt1(x) + (u || ""); }
function ovCard(title, sub) {
  var c = h("section", {class: "ov"});
  c.appendChild(h("div", {class: "ovh"}, h("h3", {}, title), sub ? h("span", {class: "meta"}, sub) : null));
  return c;
}
function spark(vals, w, hgt) {
  var ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 " + w + " " + hgt); svg.setAttribute("class", "spark");
  var mn = Math.min.apply(null, vals), mx = Math.max.apply(null, vals), rg = (mx - mn) || 1;
  var pts = vals.map(function (v, i) { return [(i / Math.max(1, vals.length - 1)) * (w - 8) + 4, hgt - 4 - (v - mn) / rg * (hgt - 8)]; });
  var path = document.createElementNS(ns, "polyline");
  path.setAttribute("points", pts.map(function (p) { return p[0].toFixed(1) + "," + p[1].toFixed(1); }).join(" "));
  svg.appendChild(path);
  var dot = document.createElementNS(ns, "circle"), lp = pts[pts.length - 1];
  dot.setAttribute("cx", lp[0]); dot.setAttribute("cy", lp[1]); dot.setAttribute("r", 3.5);
  svg.appendChild(dot);
  return svg;
}
function miniBars(vals) {  // 近 5 日小長條：紅＝買超、綠＝賣超
  var mx = Math.max.apply(null, vals.map(function (v) { return Math.abs(v); })) || 1;
  return h("span", {class: "mbars"}, vals.map(function (v) {
    return h("i", {class: v >= 0 ? "up" : "down", style: "height:" + Math.max(3, Math.abs(v) / mx * 26) + "px"});
  }));
}
function nameOf(c) { var s = BY_CODE[c]; return s ? s.p.name : c; }
function codeLink(c, extra) {
  return h("span", {class: "cl", onclick: function () { openDetail(c); }}, h("b", {}, nameOf(c)), " ", h("span", {class: "meta"}, c), extra ? " " : null, extra || null);
}

function fmt2c(x) { return x == null ? "—" : Number(x).toLocaleString(undefined, {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
// 線圖＋下方量柱（仿看盤軟體）：pts＝[{x 標籤, c 收盤, v 量, up 紅綠}]
function lineVolChart(pts, opt) {
  opt = opt || {};
  var ns = "http://www.w3.org/2000/svg", W = 360, H1 = 150, H2 = 60, GAP = 22, R = 52, L = 6, H = H1 + GAP + H2 + 4;
  var svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 " + W + " " + H); svg.setAttribute("class", "lvc");
  var el = function (tag, at, txt) { var e = document.createElementNS(ns, tag); for (var k in at) e.setAttribute(k, at[k]); if (txt != null) e.textContent = txt; svg.appendChild(e); return e; };
  var cs = pts.map(function (p) { return p.c; }), vs = pts.map(function (p) { return p.v || 0; });
  var mn = Math.min.apply(null, cs), mx = Math.max.apply(null, cs), pad = (mx - mn) * 0.08 || 1; mn -= pad; mx += pad;
  var vmx = Math.max.apply(null, vs) || 1, n = pts.length, pw = (W - R - L) / n;
  var X = function (i) { return L + pw * (i + 0.5); }, Y = function (v) { return 6 + (1 - (v - mn) / (mx - mn)) * (H1 - 12); };
  // 價格格線與右側刻度
  var step = niceStep((mx - mn) / 4);
  for (var t = Math.ceil(mn / step) * step; t <= mx; t += step) {
    el("line", {x1: L, x2: W - R + 4, y1: Y(t), y2: Y(t), class: "gl"});
    el("text", {x: W - R + 8, y: Y(t) + 4, class: "ax"}, opt.intY || step >= 1 ? Math.round(t).toLocaleString() : t.toFixed(2));
  }
  el("polyline", {points: pts.map(function (p, i) { return X(i).toFixed(1) + "," + Y(p.c).toFixed(1); }).join(" "), class: "pl"});
  // x 軸標籤
  var xn = opt.xn || 6, ev = Math.max(1, Math.floor(n / xn));
  el("line", {x1: L, x2: W - R + 4, y1: H1, y2: H1, class: "bl"});
  // 從最新一天往回每 ev 根標一次（最新日期一定有）；太靠左邊界的不標，避免第一個標籤和第二個疊在一起（例如「09/1509/29」）
  for (var i = n - 1; i >= 0; i -= ev) {
    if (X(i) - L < 22) break;
    el("line", {x1: X(i), x2: X(i), y1: H1, y2: H1 + 4, class: "bl"});
    el("text", {x: X(i), y: H1 + 16, class: "ax", "text-anchor": "middle"}, pts[i].x);
  }
  // 量柱
  var vb = H1 + GAP, vstep = niceStep(vmx / 3);
  for (var vt = vstep; vt <= vmx; vt += vstep) {
    var yy = vb + H2 - vt / vmx * H2;
    el("line", {x1: L, x2: W - R + 4, y1: yy, y2: yy, class: "gl"});
    el("text", {x: W - R + 8, y: yy + 4, class: "ax"}, Math.round(vt).toLocaleString());
  }
  pts.forEach(function (p, i) {
    var bh = (p.v || 0) / vmx * H2;
    el("rect", {x: X(i) - Math.max(0.6, pw * 0.35), y: vb + H2 - bh, width: Math.max(1.2, pw * 0.7), height: bh, class: p.up ? "vu" : "vd"});
  });
  el("line", {x1: L, x2: W - R + 4, y1: vb + H2, y2: vb + H2, class: "bl"});
  return svg;
}
function niceStep(x) {
  var p = Math.pow(10, Math.floor(Math.log10(x || 1))), f = x / p;
  return (f < 1.5 ? 1 : f < 3.5 ? 2.5 : f < 7.5 ? 5 : 10) * p;
}
function ovMarket(box, O) {
  var ix = O.idx.TWSE || [];
  if (ix.length < 2) { box.appendChild(h("p", {class: "note"}, "大盤資料還沒抓到（執行 extra 後會出現）。")); return; }
  var L = ix[ix.length - 1], d = L[0], close = L[1], chgPt = L[2], prev = close - chgPt, chg = chgPt / prev * 100;
  var v20 = ix.slice(-21, -1).map(function (r) { return r[3]; }), vavg = v20.reduce(function (a, b) { return a + b; }, 0) / (v20.length || 1);
  var c = ovCard("大盤", "資料到 " + md(d) + " 收盤");
  c.firstChild.appendChild(h("span", {class: "meta", id: "lv-ts"}));
  var tp = O.idx.TPEX || [], TL = tp[tp.length - 1];
  var tile = function (label, val, sub, sc, idv, ids) { return h("div", {class: "tile"}, h("div", {class: "meta"}, label),
    h("div", {class: "tv", id: idv || null}, val), h("div", {class: "small " + (sc || "meta"), id: ids || null}, sub)); };
  var grid = h("div", {class: "tiles"});
  grid.appendChild(tile("加權指數", fi(close), (chg >= 0 ? "▲ " : "▼ ") + fp(chg), cls(chg), "lv-twse-v", "lv-twse-s"));
  grid.appendChild(tile("上市成交值", fi(L[3]) + " 億", "平常的 " + (L[3] / vavg).toFixed(1) + " 倍（前20日均 " + fi(vavg) + " 億）"));
  if (TL) {
    var tv20 = tp.slice(-21, -1).map(function (r) { return r[3]; }), tavg = tv20.reduce(function (a, b) { return a + b; }, 0) / (tv20.length || 1);
    var tchg = TL[2] / (TL[1] - TL[2]) * 100;
    grid.appendChild(tile("櫃買指數", f2(TL[1]), (tchg >= 0 ? "▲ " : "▼ ") + fp(tchg), cls(tchg), "lv-tpex-v", "lv-tpex-s"));
    grid.appendChild(tile("上櫃成交值", fi(TL[3]) + " 億", "平常的 " + (TL[3] / tavg).toFixed(1) + " 倍"));
  }
  c.appendChild(grid);
  // 漲跌家數（普通股）
  var CN = O.cnt || {};
  [["TWSE", "上市"], ["TPEX", "上櫃"]].forEach(function (m) {
    var k = CN[m[0]];
    if (!k) return;
    var n = k[0] + k[1] + k[2] || 1;
    c.appendChild(h("div", {class: "brd"},
      h("div", {class: "bh"}, h("span", {}, h("b", {}, m[1] + "漲跌家數 "), O.rank && O.rank.date !== d ? h("span", {class: "meta small"}, md(O.rank.date)) : null),
        h("span", {}, h("b", {class: "up"}, "▲" + k[0]), h("span", {class: "meta", style: "cursor:pointer;text-decoration:underline",
          onclick: function () { state.ovLuAll = true; state.ovLu = "top"; render();
            var el = document.getElementById("lu-card"); if (el) el.scrollIntoView({behavior: "smooth"}); }}, "（漲停 " + k[3] + "）"), " ",
          h("span", {class: "meta"}, "平 " + k[2] + " "), h("b", {class: "down"}, "▼" + k[1]), h("span", {class: "meta"}, "（跌停 " + k[4] + "）"))),
      h("div", {class: "sbar"}, h("i", {class: "u", style: "width:" + (k[0] / n * 100) + "%"}), h("i", {class: "f", style: "width:" + (k[2] / n * 100) + "%"}),
        h("i", {class: "d", style: "width:" + (k[1] / n * 100) + "%"}))));
  });
  // 加權指數近三個月走勢＋成交值（紅＝上漲日、綠＝下跌日）
  var last = ix.slice(-60);
  c.appendChild(h("div", {class: "chd"}, h("b", {}, "加權指數"),
    h("div", {class: "chv " + cls(chg), id: "lv-twse-h"}, fmt2c(close) + " " + (chg >= 0 ? "▲ " : "▼ ") + fmt2c(Math.abs(chgPt)) + "（" + fp(chg) + "）")));
  c.appendChild(lineVolChart(last.map(function (r) { return {x: md(r[0]), c: r[1], v: r[3], up: r[2] >= 0}; }), {xn: 7}));
  // 櫃買指數近三個月走勢＋成交值
  if (TL) {
    var tlast = tp.slice(-60), tchgp = TL[2] / (TL[1] - TL[2]) * 100;
    c.appendChild(h("div", {class: "chd"}, h("b", {}, "櫃買指數"),
      h("div", {class: "chv " + cls(tchgp), id: "lv-tpex-h"}, fmt2c(TL[1]) + " " + (tchgp >= 0 ? "▲ " : "▼ ") + fmt2c(Math.abs(TL[2])) + "（" + fp(tchgp) + "）")));
    c.appendChild(lineVolChart(tlast.map(function (r) { return {x: md(r[0]), c: r[1], v: r[3], up: r[2] >= 0}; }), {xn: 7}));
  }
  c.appendChild(h("p", {class: "note"}, "盤中（09:00～13:30）指數數字會即時更新；台指期即時圖在大盤預估頁。"));
  box.appendChild(c);
}

function futChartNode(f) {
  if (!window.LightweightCharts) {
    var prevC = f.ref;
    return lineVolChart((f.ticks || []).map(function (t) {
      var up = t[1] >= prevC; prevC = t[1];
      return {x: t[0].slice(0, 2) + ":" + t[0].slice(2), c: t[1], v: t[2], up: up}; }), {xn: 5, intY: true});
  }
  var box = h("div", {class: "tvchart", style: "height:220px"});
  requestAnimationFrame(function () {
    tvKill("fut");
    var chart = LightweightCharts.createChart(box, tvOpts(220)); tvKeep("fut", chart);
    var area = chart.addAreaSeries({ lineColor: "#2563eb", topColor: "rgba(37,99,235,0.25)", bottomColor: "rgba(37,99,235,0.02)", lineWidth: 2,
      priceFormat: { type: "price", precision: 0, minMove: 1 } });   // 台指期是整數點，不顯示 .00
    var base = Math.floor(Date.now() / 86400000) * 86400;
    var data = [], day = 0, prevT = -1;   // 夜盤跨午夜：時間往回跳就加一天；同一分鐘重複只留最後一筆（2026-12-20）
    (f.ticks || []).forEach(function (t) {
      var hh = +t[0].slice(0, 2), mm = +t[0].slice(2, 4);
      if (t[1] == null || isNaN(hh) || isNaN(mm)) return;
      var tm = base + day + hh * 3600 + mm * 60;
      if (tm < prevT) { day += 86400; tm += 86400; }
      if (tm === prevT) data.pop();
      data.push({ time: tm, value: t[1] }); prevT = tm;
    });
    area.setData(data);
    if (f.ref) area.createPriceLine({ price: f.ref, color: "#868e96", lineWidth: 1, lineStyle: 2, axisLabelVisible: true, title: "昨收" });
    chart.timeScale().fitContent();
    window.__tvFut = { chart: chart, area: area };
  
  });
  return box;
}
function futCard() {
  var O = MARKET.ov || {}, F = O.fut || {};
  var fs = ["night", "day"].filter(function (k) { return F[k] && F[k].ticks && F[k].ticks.length; });
  fs.sort(function (a, b) { return (F[b].date + (b === "night" ? "1" : "0")).localeCompare(F[a].date + (a === "night" ? "1" : "0")); });
  var c = ovCard("台指期", "盤中即時更新（約每 1 分鐘）");
  if (!fs.length && !(LIVE && LIVE.index && LIVE.index.fut)) {
    c.appendChild(h("p", {class: "note"}, "台指期資料還沒抓到（執行 extra 後會出現）。"));
    return c;
  }
  var f = fs.length ? F[fs[0]] : null;
  var head = h("div", {class: "chd", id: "lv-fut-head"});
  var chartBox = h("div", {id: "lv-fut-chart"});
  if (f) {
    var dt0 = new Date(+f.date.slice(0, 4), +f.date.slice(4, 6) - 1, +f.date.slice(6, 8));
    if (fs[0] === "night" && (f.time || "") < "150000") dt0.setDate(dt0.getDate() + 1);
    var ds = dt0.getFullYear() + "/" + ("0" + (dt0.getMonth() + 1)).slice(-2) + "/" + ("0" + dt0.getDate()).slice(-2),
        tm = (f.time || "").replace(/^(\d\d)(\d\d)(\d\d)$/, "$1:$2:$3");
    head.appendChild(h("b", {id: "lv-fut-label"}, "台指期" + (fs[0] === "night" ? "（夜盤）" : "（日盤）")));
    head.appendChild(h("span", {class: "meta", id: "lv-fut-time"}, " " + ds + " " + tm));
    head.appendChild(h("div", {class: "chv " + cls(f.diff), id: "lv-fut-v"}, fi(f.last) + " " + (f.diff >= 0 ? "▲ " : "▼ ") + fi(Math.abs(f.diff)) + "（" + fp(f.rate) + "）"));
    chartBox.appendChild(futChartNode(f));
    c.appendChild(head); c.appendChild(chartBox);
    c.appendChild(h("p", {class: "note", id: "lv-fut-note"}, "近月合約 " + f.name + "；日盤 08:45～13:45、夜盤 15:00～隔天 05:00，即時圖由即時監控供應（約每 1 分鐘更新）。"));
  } else {
    head.appendChild(h("b", {id: "lv-fut-label"}, "台指期（日盤）"));
    head.appendChild(h("div", {class: "chv", id: "lv-fut-v"}, "—"));
    c.appendChild(head); c.appendChild(chartBox);
    c.appendChild(h("p", {class: "note", id: "lv-fut-note"}, "盤中即時圖由即時監控供應。"));
  }
  return c;
}

function ovMoney(box, O) {
  var c = ovCard("市場資金流", ""), any = false;
  [["TWSE", "上市"], ["TPEX", "上櫃"]].forEach(function (m) {
    var a = (O.insti || {})[m[0]] || [];
    if (!a.length) return;
    any = true;
    var t = a[a.length - 1];
    if (m[0] === "TWSE") c.firstChild.appendChild(h("span", {class: "meta"}, "法人資料 " + md(t.dt)));
    c.appendChild(h("div", {class: "irow"}, h("b", {}, m[1]), miniBars(a.map(function (x) { return x.t; })), h("b", {class: "iv " + cls(t.t)}, sgn1(t.t, " 億"))));
    c.appendChild(h("div", {class: "chips"}, [["外資", t.f, "f"], ["投信", t.i, "i"], ["自營", t.d, "d"]].map(function (x) {
      return h("span", {class: "chip", style: "cursor:pointer", title: "看三大法人頁",
        onclick: function () { state.instWho = x[2]; goTab("inst"); }}, x[0] + " ", h("b", {class: cls(x[1])}, sgn1(x[1], " 億")), " ›"); })));
  });
  if (any) c.appendChild(tip("小圖說明", "小圖是近 5 天的三大法人合計，最右邊是最新一天。", "insmini"));
  var mg = O.margin || {};
  if (mg.TWSE || mg.TPEX) {
    c.appendChild(h("h4", {}, "融資融券"));
    var MH = O.mgHist || [], dlt = function (a, b, u) { return a == null || b == null ? "" : (a >= b ? "+" : "") + fi(a - b) + u; };
    var mtile = function (label, val, sub, sc, ser) {
      return h("div", {class: "tile"}, h("div", {class: "meta"}, label), h("div", {class: "tv"}, val), h("div", {class: "small " + (sc || "meta")}, sub),
        ser && ser.length > 2 ? spark(ser, 140, 30) : null);
    };
    var g = h("div", {class: "tiles"}), T = mg.TWSE, P = mg.TPEX;
    if (T && T.amt != null) g.appendChild(mtile("上市融資餘額", fmt1(T.amt) + " 億", sgn1(T.amt - T.amt0, " 億"), cls(T.amt - T.amt0), MH.map(function (r) { return r[1][0]; })));
    if (T && T.short != null) g.appendChild(mtile("上市融券", fi(T.short) + " 張", dlt(T.short, T.short0, " 張") + "・券資比 " + (T.short / T.lots * 100).toFixed(2) + "%",
      cls(T.short - T.short0), MH.filter(function (r) { return r[1][2] != null; }).map(function (r) { return r[1][2]; })));
    if (P) g.appendChild(mtile("上櫃融資", fi(P.lots) + " 張", dlt(P.lots, P.lots0, " 張"), cls(P.lots - P.lots0)));
    if (P && P.short) g.appendChild(mtile("上櫃融券", fi(P.short) + " 張", dlt(P.short, P.short0, " 張") + "・券資比 " + (P.short / P.lots * 100).toFixed(2) + "%", cls(P.short - P.short0)));
    c.appendChild(g);
    c.appendChild(h("p", {class: "note"}, "資料日 " + md((T || P).date) + "；小圖是上市近 " + MH.length + " 日。融資增加＝借錢買股的人變多；融券增加＝放空的人變多，券資比高時容易軋空。"));
  }
  if (any || mg.TWSE) box.appendChild(c);
}

function ovSectors(box, O) {
  var ss = O.sectors || [];
  if (!ss.length) return;
  var days = O.secDays || 1;
  var c = ovCard("資金族群流向", "外資＋投信買賣超" + (days > 1 ? "，近 " + days + " 日" : "，最新一日"));
  var row = function (x) {
    return h("div", {class: "secr", onclick: function () { state.rules = [{k: "sec", op: "=", val: x.s}]; saveRules(); goTab("query"); }},
      h("span", {class: "sn"}, x.s), h("span", {class: "small " + cls(x.chg)}, fp(x.chg)),
      h("span", {class: "small meta"}, x.up + "漲 " + x.dn + "跌"), h("b", {class: "sv " + cls(x.f5)}, sgn1(x.f5, " 億")));
  };
  c.appendChild(h("h4", {}, "買最多"));
  ss.filter(function (x) { return x.f5 > 0; }).slice(0, 5).forEach(function (x) { c.appendChild(row(x)); });
  c.appendChild(h("h4", {}, "賣最多"));
  ss.filter(function (x) { return x.f5 < 0; }).slice(-5).reverse().forEach(function (x) { c.appendChild(row(x)); });
  c.appendChild(h("p", {class: "note"}, "漲跌是成交值加權；點族群會帶到「篩選」並套用該產業。"));
  box.appendChild(c);
}

// 產業資金流向：族群成交值占全市場比重，今天 vs 前 20 日平均（占比上升＝資金流入）
function chgTag(lab, v) { return v == null ? vtag(lab + " —", "nd") : vtag(lab + " " + sgp(v), cls(v)); }
function topTxt(x) { return x.top.map(function (t) { return t[1] + (t[2] != null ? " " + fp(t[2]) : ""); }).join("、"); }
function ovSecFlow(box, O) {
  var F = O.secFlow;
  if (!F || !(F.rows || []).length) return;
  var c = ovCard("🏭 產業資金流向", "成交值占比 vs 前 " + F.look + " 日平均｜" + md(F.date) + "・全市場 " + Number(F.total).toLocaleString() + " 億");
  var mx = Math.max.apply(null, F.rows.map(function (x) { return Math.abs(x.d); }).concat([0.5]));
  // 輪替分數（相對強弱30＋占比30＋廣度25＋法人15；舊資料無 rot 時同公式前端補算）
  var mkt = F.mktChg != null ? F.mktChg : F.rows.reduce(function (a, x) { return a + x.val * (x.chg1 || 0); }, 0) / Math.max(1, F.rows.reduce(function (a, x) { return a + x.val; }, 0));
  var clamp01 = function (v) { return Math.max(0, Math.min(1, v)); };
  F.rows.forEach(function (x) {
    x._rs = x.rs != null ? x.rs : Math.round(((x.chg1 || 0) - mkt) * 100) / 100;
    if (x.rot != null) { x._rot = x.rot; x._on = !!x.rotOn; return; }
    var br = (x.up + x.dn) ? x.up / (x.up + x.dn) : 0;
    var pts = clamp01((x._rs + 3) / 6) * 30 + clamp01(((x.r || 0) - 0.8) / 0.7) * 15 + clamp01((x.d || 0) / 2) * 15
      + br * 15 + clamp01((x.lu || 0) / 5) * 10 + (x.f5 == null ? 7 : (x.f5 > 0 && x.val ? clamp01((x.f5 / x.val) / 0.10) * 15 : 0));
    x._rot = Math.round(pts);
    x._on = x._rot >= 65 && (x.r || 0) >= 1.3 && (x.d || 0) >= 0.5 && br >= 0.45 && x._rs > 0;
  });
  var spark = function (hs) {
    var ns = "http://www.w3.org/2000/svg", W = 70, H = 20, lo = Math.min.apply(null, hs), hi = Math.max.apply(null, hs), r = hi - lo || 1;
    var svg = document.createElementNS(ns, "svg"); svg.setAttribute("viewBox", "0 0 " + W + " " + H); svg.setAttribute("width", W); svg.setAttribute("height", H);
    var pl = document.createElementNS(ns, "polyline");
    pl.setAttribute("points", hs.map(function (v, i) { return (i * W / (hs.length - 1)).toFixed(1) + "," + (H - 2 - (v - lo) / r * (H - 4)).toFixed(1); }).join(" "));
    pl.setAttribute("fill", "none"); pl.setAttribute("stroke", "currentColor"); pl.setAttribute("stroke-width", "1.5");
    svg.appendChild(pl); return svg;
  };
  var row = function (x) {
    var w = Math.round(Math.abs(x.d) / mx * 100);
    return h("div", {class: "sfr", onclick: function () { state.rules = [{k: "sec", op: "=", val: x.s}]; saveRules(); goTab("query"); }},
      h("div", {class: "sfh"}, h("b", {}, x.s), h("span", {class: "small meta"}, " 占 " + f2(x.share) + "%"),
        h("span", {class: "rotb" + (x._on ? " on" : "")}, (x._on ? "🔄輪替中 " : "輪替 ") + x._rot),
        h("span", {class: "sfd " + cls(x.d)}, (x.d > 0 ? "+" : "") + f2(x.d) + " 點")),
      h("div", {class: "sfbar"}, h("i", {class: x.d >= 0 ? "in" : "out", style: "width:" + w + "%"})),
      upDown(x.up, x.dn, 0, x.lu ? "漲停 " + x.lu : null),
      h("div", {class: "vts", style: "align-items:center"}, chgTag("今天", x.chg1), chgTag("5日", x.chg5), chgTag(F.look + "日", x.chg20), tip("主力與法人", [h("p", {}, "主力：" + topTxt(x)), h("p", {}, x.n + " 檔・成交 " + x.val + " 億，相對大盤 " + fp(x._rs) + (x.f5 != null ? "，法人 5 日 " + sgn1(x.f5, " 億") : ""))], "sec" + x.s),
        h("span", {class: cls(x.d), style: "margin-left:auto"}, spark(x.hist))));
  };
  var inflow = F.rows.filter(function (x) { return x.d > 0; }).sort(function (a, b) { return b._rot - a._rot; }),
      outflow = F.rows.filter(function (x) { return x.d < 0; }).reverse();
  c.appendChild(h("h4", {}, "資金流入（依輪替分）"));
  inflow.slice(0, 6).forEach(function (x) { c.appendChild(row(x)); });
  c.appendChild(h("h4", {}, "資金流出"));
  outflow.slice(0, 6).forEach(function (x) { c.appendChild(row(x)); });
  var t = h("table", {class: "tbl picks"}, h("tr", {}, h("th", {}, "族群"), h("th", {}, "占比"), h("th", {}, "vs " + F.look + "日"), h("th", {}, "今日"), h("th", {}, "5日"), h("th", {}, F.look + "日"), h("th", {}, "輪替分"), h("th", {}, "漲停")));
  F.rows.forEach(function (x) {
    t.appendChild(h("tr", {onclick: function () { state.rules = [{k: "sec", op: "=", val: x.s}]; saveRules(); goTab("query"); }},
      h("td", {}, x.s), h("td", {}, f2(x.share) + "%"), h("td", {class: cls(x.d)}, (x.d > 0 ? "+" : "") + f2(x.d)),
      h("td", {class: cls(x.chg1)}, fp(x.chg1)), h("td", {class: cls(x.chg5)}, fp(x.chg5)), h("td", {class: cls(x.chg20)}, fp(x.chg20)),
      h("td", {class: x._on ? "up" : ""}, (x._on ? "🔄" : "") + x._rot), h("td", {}, x.lu != null ? x.lu : "—")));
  });
  c.appendChild(h("details", {class: "grp"}, h("summary", {}, h("span", {class: "gname"}, "全部 " + F.rows.length + " 個族群")), h("div", {class: "wrap"}, t)));
  c.appendChild(tip("怎麼看", "占比＝族群成交值 ÷ 全市場（上市＋上櫃普通股）成交值；跟前 " + F.look + " 日平均比，上升代表資金往這個族群移動、下降代表撤出（小圖是近 " + F.look + " 日占比走勢）。占比上升但下跌＝量大殺出（多半是賣壓），要搭配漲跌與法人看。輪替分＝相對大盤強弱30＋占比倍數/增幅30＋上漲廣度/漲停25＋法人5日同向15，≥65 且占比≥1.3倍、增加≥0.5點、上漲比≥45%、相對強弱為正才標🔄輪替中（只顯示，不改選股）。漲跌是成交值加權。點族群會帶到「篩選」套用該產業。", "secnote"));
  box.appendChild(c);
}


// 題材資金排行（影子）：30 題材成交值占比 vs 前 20 日平均，成分重疊、占比不可相加，只顯示不計分
function ovThemeFlow(box, O) {
  var F = O.themeFlow;
  if (!F || !(F.rows || []).length) return;
  var c = ovCard("🔥 題材資金排行（影子）", "成交值占比 vs 前 " + F.look + " 日平均｜" + md(F.date) + "・全市場 " + Number(F.total).toLocaleString() + " 億");
  var mx = Math.max.apply(null, F.rows.map(function (x) { return Math.abs(x.d); }).concat([0.5]));
  var row = function (x) {
    var w = Math.round(Math.abs(x.d) / mx * 100);
    return h("div", {class: "sfr"},
      h("div", {class: "sfh"}, h("b", {}, x.s), h("span", {class: "small meta"}, " 占 " + f2(x.share) + "%" + (x.streak >= 2 ? "・連 " + x.streak + " 日" : "")),
        h("span", {class: "sfd " + cls(x.d)}, (x.d > 0 ? "+" : "") + f2(x.d) + " 點")),
      h("div", {class: "sfbar"}, h("i", {class: x.d >= 0 ? "in" : "out", style: "width:" + w + "%"})),
      upDown(x.up, x.dn, 0, x.lu ? "漲停 " + x.lu : null),
      h("div", {class: "vts"}, chgTag("今天", x.chg1), chgTag("5日", x.chg5), x.r != null ? vtag("占比 " + f2(x.r) + " 倍") : null,
        tip("主力", [h("p", {}, topTxt(x)), h("p", {}, x.n + " 檔・成交 " + x.val + " 億")], "thm" + x.s)));
  };
  c.appendChild(h("h4", {}, "資金流入"));
  F.rows.filter(function (x) { return x.d > 0; }).slice(0, 6).forEach(function (x) { c.appendChild(row(x)); });
  c.appendChild(h("h4", {}, "資金流出"));
  F.rows.filter(function (x) { return x.d < 0; }).slice(-6).reverse().forEach(function (x) { c.appendChild(row(x)); });
  var t = h("table", {class: "tbl picks"}, h("tr", {}, h("th", {}, "題材"), h("th", {}, "占比"), h("th", {}, "vs " + F.look + "日"), h("th", {}, "今日"), h("th", {}, "5日"), h("th", {}, "連流入"), h("th", {}, "漲停")));
  F.rows.forEach(function (x) {
    t.appendChild(h("tr", {}, h("td", {}, x.s), h("td", {}, f2(x.share) + "%"),
      h("td", {class: cls(x.d)}, (x.d > 0 ? "+" : "") + f2(x.d)),
      h("td", {class: cls(x.chg1)}, fp(x.chg1)), h("td", {class: cls(x.chg5)}, fp(x.chg5)),
      h("td", {}, x.streak >= 2 ? x.streak + " 日" : "—"), h("td", {}, x.lu || "—")));
  });
  c.appendChild(h("details", {class: "grp"}, h("summary", {}, h("span", {class: "gname"}, "全部 " + F.rows.length + " 個題材")), h("div", {class: "wrap"}, t)));
  c.appendChild(h("div", {class: "vts"}, vtag("👻 只觀察，不影響選股", "warn")));
  c.appendChild(tip("怎麼看", "影子版：30 個熱門題材成分股人工對照、成分會重疊，各題材占比以全市場成交值為分母、不可相加。占比上升但下跌＝量大殺出，要搭配漲跌看。只顯示觀察，不改選股計分。", "thmnote"));
  box.appendChild(c);
}

function ovTdcc(box, O) {
  var c = ovCard("大戶這一週", O.tdcc ? "集保週資料，資料到 " + md(O.tdcc) : "");
  var a = STOCKS.filter(function (s) { return s.p.e.bigChg != null; });
  if (!a.length) {
    c.appendChild(h("p", {class: "note"}, "千張大戶持股比例每週公布一次" + (O.tdcc ? "，目前只有 " + md(O.tdcc) + " 這一週" : "") + "；下一週資料進來後，這裡會列出增持／減持最多的股票。"));
    box.appendChild(c); return;
  }
  var show = function (title, arr) {
    c.appendChild(h("h4", {}, title));
    arr.forEach(function (s) {
      var e = s.p.e;
      c.appendChild(h("div", {class: "lr"}, codeLink(s.p.code, h("span", {class: "meta small"}, s.p.sec || "")),
        h("b", {class: cls(e.bigChg)}, fmt1(e.big - e.bigChg) + "% → " + fmt1(e.big) + "%")));
    });
    c.appendChild(h("button", {class: "btn wide", onclick: function () {
      arr.forEach(function (s) { if (!isWatched(s.p.code)) toggleWatch(s.p.code); }); this.textContent = "已加入追蹤 ✓";
    }}, "追蹤這 " + arr.length + " 檔"));
  };
  a.sort(function (x, y) { return y.p.e.bigChg - x.p.e.bigChg; });
  show("持股比例增加", a.slice(0, 5));
  show("持股比例減少", a.slice(-5).reverse());
  box.appendChild(c);
}

// 盤中監控記下的大額成交／委買賣大單（只有監控名單：今日候選＋自訂）
function ovLive(box) {
  if (!LIVE || !LIVE.events || !LIVE.events.length) return;
  ovFlow(box, "pick");
  ovFlow(box);
  // 只列大額成交、大掛單、策略訊號、連買連賣；其他純記錄事件沒有掛單張數，以前會被當成掛單顯示成 undefined（2026-12-31 修）
  var evs = LIVE.events.filter(function (e) { return e.type === "big" || e.type === "sig" || e.type === "streak" || (e.size != null && e.price != null); });
  if (!evs.length) return;
  var c = ovCard("盤中大單與訊號", md(LIVE.date) + "・監控名單");
  var by = {};
  evs.forEach(function (e) {
    var g = by[e.code] = by[e.code] || {code: e.code, name: e.name, n: 0, buy: 0, sell: 0, val: 0, walls: [], sigs: [], last: e};
    if (e.type === "big") { g.n++; g.val += e.val; g.buy += e.buy || 0; g.sell += e.sell || 0; }
    else if (e.type === "sig") g.sigs.push({k: e.sig, s: e.side});
    else if (e.type === "streak") g.sigs.push({k: "大單連" + (e.side === "short" ? "賣" : "買") + " " + e.n + " 次", s: e.side});
    else g.walls.push(e);
    g.last = e;
  });
  var rows = Object.keys(by).map(function (k) { return by[k]; }).sort(function (a, b) { return b.val - a.val; });
  rows.forEach(function (g) {
    var lean = g.buy > g.sell * 1.3 ? ["外盤多", "up"] : g.sell > g.buy * 1.3 ? ["內盤多", "down"] : ["均衡", ""];
    var wb = g.walls.filter(function (w) { return w.side === "bid"; }).length, wa = g.walls.length - wb;
    c.appendChild(h("div", {class: "lr", onclick: BY_CODE[g.code] ? function () { openDetail(g.code); } : null},
      h("span", {class: "cl"}, h("b", {}, g.name || g.code), " ", h("span", {class: "meta"}, g.code)),
      h("span", {class: "small"}, g.n ? "大額成交 " + g.n + " 次・" + fmt1(g.val / 1e8) + " 億 " : "", g.n ? h("b", {class: lean[1]}, lean[0]) : null,
        g.walls.length ? h("span", {class: "meta"}, "　大掛單 買" + wb + "／賣" + wa) : null,
        g.sigs.length ? h("span", {}, g.sigs.map(function (k) { return h("span", {class: "ic " + (k.s === "short" ? "down" : "up"), style: "margin-left:4px"}, k.k); })) : null)));
  });
  c.appendChild(h("details", {class: "grp"}, h("summary", {}, h("span", {class: "gname"}, "逐筆紀錄（" + evs.length + "）")),
    h("div", {}, evs.slice().reverse().map(function (e) {
      return h("div", {class: "small lr"}, h("span", {class: "meta"}, e.t), h("span", {}, e.code + " " + e.name),
        e.type === "streak" ? h("span", {}, h("b", {class: e.side === "short" ? "down" : "up"}, "大單連" + (e.side === "short" ? "賣" : "買") + " " + e.n + " 次"), " " + fmt1(e.val / 1e8) + " 億") :
        e.type === "sig" ? h("span", {}, e.side === "short" ? "空 " : "多 ", h("b", {class: e.side === "short" ? "down" : "up"}, e.sig), " @" + e.z + (e.vwap ? "（均價 " + e.vwap + "）" : "") + (e.skip ? "・開盤不符，僅參考" : "")) :
        e.type === "big" ? h("span", {}, "成交 " + fmt1(e.val / 1e8) + " 億 ", h("b", {class: /均衡/.test(e.lean || "") ? "" : /偏買|外盤/.test(e.lean || "") ? "up" : /偏賣|內盤/.test(e.lean || "") ? "down" : ""}, e.lean))
          : h("span", {}, (e.side === "bid" ? "委買 " : "委賣 ") + fi(e.size) + " 張 @" + e.price, h("span", {class: "meta"}, "（" + fmt1(e.val / 1e8) + " 億）")),
        h("span", {class: cls(e.pct) + " small"}, fp(e.pct)));
    }))));
  c.appendChild(tip("怎麼算的", "門檻依各檔近5日均成交值調整（大額成交：60 秒內約均值 5%；大掛單：單一價位約均值 3%）。外盤／內盤是用成交價對委買賣價粗估（約 15 秒取樣一次），看不到是誰下單。盤中約每 1 分鐘更新。", "howbig"));
  box.appendChild(c);
}

// 全市場大單打入（盤中選股提示）：訊號價、收盤後到收盤的結果
function ovFlow(box, kind) {
  var isPick = kind === "pick";
  var F = LIVE.events.filter(function (e) { return e.type === (isPick ? "pick" : "flow"); });
  if (!F.length) return;
  var c = ovCard(isPick ? "📈 盤中選股訊號（全市場）" : "💥 大單打入（全市場）", md(LIVE.date) + "・" + F.length + " 則");
  var done = F.filter(function (e) { return e.ret != null; });
  if (done.length) {
    ["long", "short"].forEach(function (k) {
      var r = done.filter(function (e) { return e.side === k; });
      if (!r.length) return;
      var avg = r.reduce(function (a, e) { return a + e.ret; }, 0) / r.length, win = r.filter(function (e) { return e.ret > 0; }).length;
      if (!c.querySelector(".wr")) c.appendChild(winHead("到收盤"));
      c.appendChild(winRow(k === "long" ? "🔴 多方" : "🟢 空方", {n: r.length, win: Math.round(win / r.length * 100), avg: avg}, 0, " 則"));
    });
    c.appendChild(h("div", {class: "vts"}, vtag("已扣約 0.35% 成本"), vtag("還沒回測", "warn")));
  }
  var line = function (e) {
    return h("div", {class: "evr", onclick: BY_CODE[e.code] ? function () { openDetail(e.code); } : null},
      h("span", {class: "tag"}, e.t.slice(0, 5)),
      h("div", {}, h("b", {}, h("span", {class: e.side === "short" ? "down" : "up"}, e.side === "short" ? "空 " : "多 "), e.name), h("div", {class: "tag"}, e.code + "・" + (isPick ? (e.ratio != null ? "量 " + fmt1(e.ratio) + " 倍" : "量 " + fmt1(e.pace) + " 倍") : fmt1(e.val / 1e8) + " 億"))),
      e.ret == null ? h("span", {class: "tag"}, "還沒收盤") : h("span", {class: "dt", role: "img", "aria-label": "到收盤 " + fp(e.ret)}, h("i", {class: cls(e.ret), style: (e.ret > 0 ? "left" : "right") + ":50%;width:" + pc1(Math.min(50, Math.abs(e.ret) / mxr * 50))})),
      e.ret == null ? h("b", {class: cls(e.pct)}, fp(e.pct)) : h("b", {class: cls(e.ret)}, fp(e.ret)));
  };
  var mxr = Math.max.apply(null, [3].concat(done.map(function (e) { return Math.abs(e.ret); }))), L = F.slice().reverse(), CAP = 12;
  L.slice(0, CAP).forEach(function (e) { c.appendChild(line(e)); });
  if (L.length > CAP) c.appendChild(h("details", {class: "grp", "data-k": "flow" + kind}, h("summary", {}, h("span", {class: "gname"}, "看其他 " + (L.length - CAP) + " 則")), h("div", {style: "padding:0 10px 8px"}, L.slice(CAP).map(line))));
  if (isPick) c.appendChild(tip("怎麼抓的", "09:10～12:30 全市場收錄股約每分鐘掃一次：這一分鐘剛創當日新高、量比（近 5 分鐘成交量 ÷ 近 5 日同一時段的平均，沒有就用全天平均）≥ 3、主動買（外盤）占 ≥ 65%、漲 1%～8%、在開盤價之上＝強；剛破當日新低、主動賣占 ≥ 65%、跌幅對稱、在開盤價之下、可當沖＝弱。內外盤用上一輪最佳買賣價粗分。每檔每天只報一次。尚未回測，收盤後的「到收盤報酬」已扣約 0.35% 成本，累積後再評估。", "howpick"));
  else c.appendChild(tip("怎麼抓的", "全市場收錄股約每分鐘掃一次：一分鐘內成交值 ≥ 近5日均成交值 5%（3000 萬～5 億），外盤成交、漲 1%～7.5%、在開盤價之上＝多；內盤、跌 1%～7.5%、在開盤價之下＝空。09:05～13:00，同一檔 30 分鐘內只報一次。尚未回測，收盤後的「到收盤報酬」已扣約 0.35% 成本，累積後再評估要不要用。", "howflow"));
  box.appendChild(c);
}

// 盤後排行：成交值／漲幅／跌幅前 5（橫條）
function ovRank(box, O) {
  var R = O.rank;
  if (!R || !R.val || !R.val.length) return;
  var tab = state.ovRank || "val", c = ovCard("盤後排行", "資料到 " + md(R.date));
  var seg = h("div", {class: "seg"});
  [["val", "成交值"], ["up", "漲幅"], ["dn", "跌幅"]].forEach(function (t) {
    seg.appendChild(chip(t[1], tab === t[0], function () { state.ovRank = t[0]; render(); }));
  });
  c.appendChild(seg);
  var rows = R[tab] || [], mx = Math.max.apply(null, rows.map(function (r) { return tab === "val" ? r[4] : Math.abs(r[3]); })) || 1;
  rows.forEach(function (r, i) {
    var v = tab === "val" ? r[4] : Math.abs(r[3]);
    c.appendChild(h("div", {class: "hb", onclick: BY_CODE[r[0]] ? function () { openDetail(r[0]); } : null},
      h("span", {class: "nm"}, h("span", {class: "meta"}, (i + 1) + " "), h("b", {}, r[1]), h("span", {class: "meta small"}, " " + r[0])),
      h("span", {class: "tr"}, h("i", {class: tab === "val" ? "" : cls(r[3]), style: "width:" + Math.max(4, v / mx * 100) + "%"})),
      h("span", {class: "small"}, tab === "val" ? fmt1(r[4]) + " 億 " : "", h("b", {class: cls(r[3])}, fp(r[3])))));
  });
  if (tab !== "val") c.appendChild(h("p", {class: "note"}, "只列成交值 3000 萬以上的普通股。"));
  box.appendChild(c);
}

// 漲停前 10 檔（依成交值）：量能、連板、法人；昨天名單今天表現；近 20 日隔日統計
function overnightBox() {
  var N = MARKET && MARKET.ov && MARKET.ov.overnight;
  if (!N || !N.today) return document.createTextNode("");
  var box = h("div", {});
  var T = N.today, NM = N.names, BT = N.bt || {};
  var EXK = {lu: "ro", rev: "rc", ld: "ro", weak: "ro"};
  var c = ovCard("🌙 隔日沖觀察名單", md(T.date) + " 收盤後・" + (T.regime || "—"));
  var LT = {green: "🟢", yellow: "🟡", red: "🔴"}, RK = T.risk;
  if (RK) {
    var LW = {green: "照常", yellow: "減量", red: "減半或不做"};
    c.appendChild(h("div", {class: "lamps"}, [["做多", RK.long], ["做空", RK.short]].map(function (z) {
      return h("div", {class: "lamp"}, h("span", {}, LT[z[1]] || "⚪"), h("div", {}, z[0], h("div", {class: "tag"}, LW[z[1]] || "沒有資料"))); })));
    c.appendChild(tip("隔夜風險怎麼看", h("div", {}, h("p", {}, RK.advice), h("p", {}, (RK.at ? RK.at + "・" : "") + (RK.notes || []).join("、"))), "onrisk"));
  }
  var HG = LIVE && LIVE.hedge && LIVE.hedge.date === T.date ? LIVE.hedge : null;
  if (HG) c.appendChild(h("details", {class: "small", style: "margin:2px 0"},
    h("summary", {class: HG.need ? "warn" : "meta"}, "🌃 夜盤避險（" + HG.at + "）：" + (HG.need ? (HG.lots ? HG.side + "約 " + HG.lots + " 口微台指" : HG.side + "微台指避險") : "不需避險")),
    h("div", {class: "meta", style: "white-space:pre-line"}, HG.text)));
  var empty = [];
  Object.keys(NM).forEach(function (k) {
    var rs = T.rows.filter(function (r) { return r.k === k; });
    var isShort = k === "ld" || k === "weak";
    if (!rs.length) { empty.push(NM[k]); return; }
    var btk = BT[k];
    c.appendChild(h("div", {style: "margin-top:12px"}, h("b", {style: "font-size:17px"}, (isShort ? "🟩 " : "🟥 ") + NM[k] + " " + rs.length + " 檔")));
    c.appendChild(h("div", {class: "flowr"}, h("span", {}, isShort ? "🌆 尾盤融券賣" : "🌆 尾盤現股買"), h("em", {}, "→"), h("span", {}, "🌙 抱一晚"), h("em", {}, "→"), h("span", {}, EXK[k] === "ro" ? "🌅 隔天開盤出" : "🌇 隔天收盤前出")));
    if (btk) { c.appendChild(winHead("歷史 " + btk.n + " 筆"));
      c.appendChild(winRow("開盤出", {n: btk.n, win: btk.wo, avg: btk.ro})); c.appendChild(winRow("收盤出", {n: btk.n, win: btk.wc, avg: btk.rc}));
      c.appendChild(h("div", {class: "vts"}, vtag("⚠️ 假設漲停都買得到，會高估", "warn"))); }
    c.appendChild(tip("怎麼進出", (isShort ? "盤中收到初篩提醒的，尾盤融券賣出（收盤價附近）；等這份正式名單的，用 14:00～14:30 盤後定價" : "盤中收到初篩提醒的，13:20 後分批現股買進；等這份正式名單的，用 14:00～14:30 盤後定價，不一定買得到") +
      "；隔天" + (EXK[k] === "ro" ? "開盤集合競價出場，不等盤中。" : "看走勢：開高守均價線續抱、跌破昨收出場，收盤前了結。"), "on" + k));
    rs.slice(0, 5).forEach(function (r) {
      var s = BY_CODE[r.c];
      c.appendChild(h("div", {class: "sfr", onclick: s ? function () { openDetail(r.c); } : null},
        h("div", {class: "vch"}, h("div", {}, h("b", {}, r.c + " " + r.n), " ", dispBadge(s && s.m)), h("div", {style: "text-align:right;white-space:nowrap"}, h("b", {class: cls(r.chg)}, r.close), " ", h("span", {class: "small " + cls(r.chg)}, sgp(r.chg, 1)))),
        h("div", {class: "vts"}, vtag("💰 " + f1yi(r.val)), r.sealTime ? vtag("🔒 " + r.sealTime + " 封") : null, r.openCnt ? vtag("🔓 開板 " + r.openCnt + " 次", "warn") : null,
          r.sealQ != null ? h("span", {class: "vt", title: "只記錄，不影響名單"}, "封板 ", h("span", {style: "display:inline-block;width:46px;height:7px;border-radius:4px;background:var(--line);overflow:hidden;margin:0 5px"}, h("i", {style: "display:block;height:100%;background:var(--accent);width:" + pc1(r.sealQ)})), String(r.sealQ)) : null)));
    });
    if (rs.length > 5) c.appendChild(h("details", {}, h("summary", {class: "small meta"}, "另 " + (rs.length - 5) + " 檔"),
      rs.slice(5).map(function (r) { return h("div", {class: "small"}, r.c + " " + r.n + " " + r.close + "（" + (r.chg > 0 ? "+" : "") + f2(r.chg) + "%）"); })));
  });
  if (!T.rows.length) c.appendChild(h("p", {class: "small meta"}, "今天沒有符合的股票。"));
  else if (empty.length) c.appendChild(h("div", {class: "vts"}, empty.map(function (x) { return vtag(x + " 0", "nd"); })));
  var P = N.prev;
  if (P && P.rows.length) {
    var done = P.rows.filter(function (r) { return r[r.exit || "ro"] != null; });
    var avg = done.length ? done.reduce(function (a, r) { return a + r[r.exit || "ro"]; }, 0) / done.length : null;
    var t = h("table", {class: "irk"}, h("tr", {}, h("th", {}, "類別"), h("th", {}, "股票"), h("th", {}, "開盤出"), h("th", {}, "收盤出")));
    P.rows.forEach(function (r) {
      t.appendChild(h("tr", {}, h("td", {class: "meta"}, NM[r.k]), h("td", {}, h("b", {}, r.c), " " + r.n),
        h("td", {class: cls(r.ro)}, r.ro == null ? "—" : (r.ro > 0 ? "+" : "") + f2(r.ro) + "%"), h("td", {class: cls(r.rc)}, r.rc == null ? "—" : (r.rc > 0 ? "+" : "") + f2(r.rc) + "%")));
    });
    c.appendChild(h("details", {style: "margin-top:10px"}, h("summary", {}, "📅 上一份名單" + (P.date ? "（" + md(P.date) + "）" : "") + "的結果：" + done.length + " 檔、平均 " + (avg == null ? "—" : (avg > 0 ? "+" : "") + f2(avg) + "%")), h("div", {class: "wrap"}, t)));
  }
  var bt = Object.keys(NM).map(function (k) {
    var b = BT[k];
    return h("div", {style: "margin:8px 0"}, h("b", {class: "small"}, NM[k]), b ? h("span", {class: "tag"}, "　" + b.n + " 筆／" + b.days + " 天") : null,
      winRow("開盤出", b && {n: b.n, win: b.wo, avg: b.ro}), winRow("收盤出", b && {n: b.n, win: b.wc, avg: b.rc}));
  });
  c.appendChild(h("details", {style: "margin-top:6px"}, h("summary", {}, "📐 策略規則與回測"),
    h("div", {class: "small meta", style: "margin-top:4px"}, "大盤：" + (T.regime || "—") + "・近 3 日 " + (T.m3 > 0 ? "+" : "") + f2(T.m3) + "%；放空兩類只在空頭趨勢且大盤近 3 日下跌時列出（今天" + (T.shortOk ? "開放" : "不列") + "）"),
    h("div", {style: "margin-top:6px"}, h("b", {class: "small"}, "近 " + N.btDays + " 日回測（扣成本 0.571%，含滑價；假設漲停都買得到，會高估）")), bt,
    h("p", {class: "note"}, "強勢漲停＝收漲停但盤中曾打開、長紅實體 ≥ 60%、量 < 5 日均量 3 倍；急跌翻紅＝跌 ≥ 5% 但收紅 K、收在當日上半部、不爆量；跌停放空＝跌停曾打開、長黑、上影短、不爆量、開盤沒大跳空；弱勢放空＝跌 7% 以上收最低、長黑無上影、不爆量。爆量四類都明顯變差。放空樣本多來自 2026，2024／2025 空頭日是賠的。只是觀察名單，不是買賣建議。")));
  c.appendChild(overnightHowTo());
  box.appendChild(c);
  return box;
}

function overnightHowTo() {
  var step = function (t, body) { return h("div", {style: "margin:8px 0"}, h("b", {}, t), h("div", {class: "small"}, body)); };
  var li = function (arr) { return h("ul", {style: "margin:4px 0 0 18px;padding:0"}, arr.map(function (x) { return h("li", {}, x); })); };
  return h("details", {style: "margin-top:10px"}, h("summary", {}, h("b", {}, "🧭 操作執行方式")),
    step("① 13:50～14:10 看名單", li(["收盤後系統自動更新（Discord 會推播），看最上面標題的日期；不是今天的名單不要用。",
      "掛「處置／注意」標記的先跳過（撮合方式不同、流動性差）。",
      "名單多時挑成交值大的前 3～5 檔，同族群只挑 1～2 檔分散。"])),
    step("② 14:00～14:30 盤後定價交易下單（以今日收盤價成交）", li(["做多：現股買進（下單選「盤後定價」）；14:30 撮合，買單多於賣單時依電腦隨機分配，不保證成交（漲停股常買不到，買不到就算了，不要隔天開盤追）。",
      "放空：融券賣出（盤後定價）；先確認這檔今天可融券、券源足、沒有「平盤下不得放空」限制，盤後定價能否用信用交易以券商為準。",
      "部位：每檔不超過總資金 10%、單檔金額不超過近 5 日均成交值的 0.5%；全部加起來建議 ≤ 30%。"])),
    step("③ 隔天出場（照表操課，不凹單）", li(["強勢漲停、跌停放空、弱勢放空：08:30～09:00 掛「市價」（或跌停價賣出／漲停價回補），用開盤價成交出場。",
      "急跌翻紅：回測抱到收盤較好，13:25～13:30 收盤集合競價賣出；若開盤就跳空跌 3% 以上，開盤先出（保護性停損，未回測）。",
      "現股做多：T 日買、T+1 賣，資金 T+2 交割，買進當天就要有足額款項。"])),
    step("④ 隔夜風險與夜盤避險", li(["名單推播時附「隔夜風險」燈號（美股期貨、VIX）：🔴 做多減半或不做、🟡 減量、🟢 照常；放空另有一顆燈（美股強時不放空）。",
      "美股開盤後 10 分鐘（冬令約 22:40、夏令約 21:40）推「夜盤避險提示」：美股期貨或台指夜盤跌超過 0.5%，建議放空微台指（每 100 萬做多部位約 3 口；回測隔日沖對大盤跳空 beta≈1），隔天開盤出隔日沖時一起平倉。",
      "口數依設定的部位金額（overnight.capital，預設 100 萬）計算，請依自己實際部位調整。"])),
    step("⑤ 什麼時候不做", li(["名單空白、或盤後有重大利空／個股公告（法說、減資、處置）。",
      "放空：大盤已連 3 天反彈時系統不會列（反彈日放空回測賠 3% 以上）。",
      "連續 3 筆虧損先停手，看「📊 績效・檢討」裡隔日沖的實際紀錄再決定。"])),
    h("p", {class: "small meta"}, "成本：手續費 0.1425%×折扣（買賣各一次）＋證交稅 0.3%（隔日沖沒有當沖減半），合計 0.571%（含滑價來回 0.1%）；融券另有借券費／融券手續費約 0.08%。"));
}

function ovLimitUp(box, O) {
  var L = O.lu;
  if (!L) return;
  var tab = state.ovLu || "top", showAll = !!state.ovLuAll, rows = showAll && L.all ? L.all : L.top;
  var c = ovCard(showAll ? "今日漲停全部 " + L.total + " 檔（依成交值）" : "漲停前 10 檔（依成交值）", "資料到 " + md(L.date));
  c.id = "lu-card";
  var sub = h("span", {class: "meta", style: "cursor:pointer;text-decoration:underline",
    onclick: function () { state.ovLuAll = !state.ovLuAll; state.ovLu = "top"; render(); }},
    "今日漲停 " + L.total + " 檔" + (showAll ? "（收合）" : "（點開看全部）"));
  c.firstChild.appendChild(sub);
  var seg = h("div", {class: "seg"});
  [["top", "今日漲停"], ["prev", "昨日漲停今天"]].forEach(function (t) {
    seg.appendChild(chip(t[1], tab === t[0], function () { state.ovLu = t[0]; render(); })); });
  c.appendChild(seg);
  var zh = function (v) { return v == null ? "—" : (v > 0 ? "+" : "") + fi(v); };
  if (tab === "top") {
    var t = h("table", {class: "tbl picks"}, h("tr", {}, h("th", {}, "股票"), h("th", {}, "成交"), h("th", {}, "量比"), h("th", {}, "外資"), h("th", {}, "投信")));
    rows.forEach(function (r) {
      t.appendChild(h("tr", {onclick: BY_CODE[r.c] ? function () { openDetail(r.c); } : null},
        h("td", {}, h("b", {}, r.c), " " + r.n, h("div", {class: "tag"}, (r.streak > 1 ? "連" + r.streak + "板" : "首板") + (r.open ? "・開盤即漲停" : ""))),
        h("td", {}, fmt1(r.val) + "億"), h("td", {}, r.ratio == null ? "—" : f2(r.ratio)),
        h("td", {class: cls(r.f || 0)}, zh(r.f)), h("td", {class: cls(r.t || 0)}, zh(r.t))));
    });
    c.appendChild(h("div", {class: "wrap"}, t));
    c.appendChild(h("p", {class: "note"}, "外資、投信為當日買賣超（張）；「—」＝當天法人資料未取得。"));
  } else if (L.prev) {
    var t2 = h("table", {class: "tbl picks"}, h("tr", {}, h("th", {}, "股票"), h("th", {}, "進場"), h("th", {}, "開→收"), h("th", {}, "收盤")));
    L.prev.rows.forEach(function (r) {
      t2.appendChild(h("tr", {onclick: BY_CODE[r.c] ? function () { openDetail(r.c); } : null},
        h("td", {}, h("b", {}, r.c), " " + r.n), h("td", {class: cls(r.gap)}, fp(r.gap)), h("td", {class: cls(r.oc)}, fp(r.oc)), h("td", {class: cls(r.chg)}, fp(r.chg))));
    });
    c.appendChild(h("p", {class: "small"}, md(L.prev.from) + " 漲停前 10 檔，在 " + md(L.prev.d) + " 的表現："));
    c.appendChild(h("div", {class: "wrap"}, t2));
  }
  var S = L.stats;
  if (S && S.n) {
    c.appendChild(h("h4", {}, "漲停後隔天（近 " + S.days + " 日・" + S.n + " 檔次）"));
    c.appendChild(h("div", {class: "dvs"}, divRow("隔天開盤", S.gap, 5), divRow("開盤到收盤", S.oc, 5), divRow("盤中最高", S.hi, 5)));
    c.appendChild(h("div", {class: "vts"}, vtag("開盤後上漲機率 " + S.ocWin + "%"), vtag("再漲停 " + S.again + "%"), vtag("⚠️ 隔天不追高", "warn")));
    c.appendChild(tip("為什麼不追", "多半在開盤跳空就反映，盤中常拉回：漲停股隔天不追高，候選的開盤濾網也是這個原因。盤中最高是跟開盤價比。", "lunote"));
  }
  box.appendChild(c);
}

// 正負長條圖（期貨未平倉）
function pnBars(pts) {
  var ns = "http://www.w3.org/2000/svg", W = 340, H = 110, top = 6, bot = 18, n = pts.length;
  var svg = document.createElementNS(ns, "svg"); svg.setAttribute("viewBox", "0 0 " + W + " " + H); svg.setAttribute("class", "oib");
  var mx = Math.max.apply(null, pts.map(function (p) { return Math.abs(p.v); })) || 1;
  var allNeg = pts.every(function (p) { return p.v <= 0; }), allPos = pts.every(function (p) { return p.v >= 0; });
  var zy = allNeg ? top : allPos ? H - bot : top + (H - top - bot) / 2, sc = (allNeg || allPos ? H - top - bot : (H - top - bot) / 2) / mx;
  var bw = (W - 8) / n, mk = function (t, a) { var e = document.createElementNS(ns, t); for (var k in a) e.setAttribute(k, a[k]); svg.appendChild(e); return e; };
  pts.forEach(function (p, i) {
    var hh = Math.max(1, Math.abs(p.v) * sc), x = 4 + i * bw + bw * 0.15;
    mk("rect", {x: x.toFixed(1), y: (p.v >= 0 ? zy - hh : zy).toFixed(1), width: (bw * 0.7).toFixed(1), height: hh.toFixed(1), class: p.v >= 0 ? "u" : "d"});
    if (i === 0 || i === n - 1 || i === Math.floor(n / 2)) { var t = mk("text", {x: (x + bw * 0.35).toFixed(1), y: H - 4, class: "ax", "text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle"}); t.textContent = p.x; }
  });
  mk("line", {x1: 0, x2: W, y1: zy, y2: zy, class: "z"});
  return svg;
}

// 期貨籌碼：台指期三大法人未平倉＋選擇權 Put/Call 比
function ovFutOI(box, O) {
  var oi = (O.oi || []).filter(function (r) { return r[1][0] != null; });
  if (!oi.length) return;
  var L = oi[oi.length - 1], P = oi.length > 1 ? oi[oi.length - 2] : null, v = L[1];
  var c = ovCard("期貨籌碼", "台指期，資料到 " + md(L[0]));
  var chgF = P ? v[0] - P[1][0] : null;
  c.appendChild(h("div", {class: "chd"}, h("b", {}, "外資台指期未平倉（淨口數）"),
    h("div", {class: "chv " + cls(v[0])}, (v[0] >= 0 ? "淨多 " : "淨空 ") + fi(Math.abs(v[0])) + " 口",
      chgF != null ? h("span", {class: "small " + cls(chgF)}, "　較前日 " + (chgF >= 0 ? "+" : "") + fi(chgF)) : null)));
  c.appendChild(pnBars(oi.slice(-20).map(function (r) { return {x: md(r[0]), v: r[1][0]}; })));
  c.appendChild(h("div", {class: "chips"}, [["外資當日", v[1]], ["投信未平倉", v[2]], ["自營未平倉", v[4]]].map(function (x) {
    return h("span", {class: "chip"}, x[0] + " ", h("b", {class: cls(x[1])}, (x[1] > 0 ? "+" : "") + fi(x[1]) + " 口")); })));
  var pc = (O.pcr || []).filter(function (r) { return r[1][1] != null; });
  if (pc.length) {
    var pl = pc[pc.length - 1][1], pv = pc.length > 1 ? pc[pc.length - 2][1][1] : null;
    var g = h("div", {class: "tiles"});
    g.appendChild(h("div", {class: "tile"}, h("div", {class: "meta"}, "P/C 比（未平倉）"), h("div", {class: "tv " + (pl[1] >= 100 ? "up" : "down")}, f2(pl[1]) + "%"),
      h("div", {class: "small meta"}, pv != null ? "前日 " + f2(pv) + "%" : ""), pc.length > 2 ? spark(pc.slice(-20).map(function (r) { return r[1][1]; }), 140, 30) : null));
    g.appendChild(h("div", {class: "tile"}, h("div", {class: "meta"}, "P/C 比（成交量）"), h("div", {class: "tv"}, f2(pl[0]) + "%"),
      h("div", {class: "small meta"}, "資料到 " + md(pc[pc.length - 1][0]))));
    c.appendChild(g);
  }
  c.appendChild(tip("怎麼看", "紅＝淨多單、綠＝淨空單（近 20 日）。外資淨空單變多通常代表看壞後市或避險增加。P/C 未平倉比一般解讀：高於 100% 偏多、低於 100% 偏空，只是參考。", "oinote"));
  box.appendChild(c);
}

// 除權息提醒：之後幾個交易日；今日候選／追蹤中的股票標 ★ 排前面
function ovExr(box, O) {
  var ex = O.exr || [];
  if (!ex.length) return;
  var star = function (code) { return !!(PICK_BY_CODE[code] || SHORT_BY_CODE[code] || isWatched(code)); };
  var byD = {}, ds = [];
  ex.forEach(function (x) { if (!byD[x.d]) { byD[x.d] = []; ds.push(x.d); } byD[x.d].push(x); });
  var c = ovCard("除權息提醒", "最近 " + Math.min(3, ds.length) + " 個除權息日");
  var item = function (x) {
    var t = (x.k || "息") + (x.cash ? " " + (+x.cash.toFixed(2)) + " 元" : "") + (x.stk ? " 配股" : "") + (x.y ? "（" + x.y.toFixed(1) + "%）" : "");
    return h("span", {class: "exi" + (star(x.code) ? " star" : ""), onclick: BY_CODE[x.code] ? function () { openDetail(x.code); } : null},
      star(x.code) ? "★ " : "💰 ", h("b", {}, x.name), " " + t);
  };
  ds.slice(0, 3).forEach(function (d) {
    var a = byD[d].slice().sort(function (p, q) { return (star(q.code) - star(p.code)) || (q.val - p.val); });
    c.appendChild(h("div", {class: "exd"}, md(d) + "（" + "日一二三四五六"[new Date(d + "T00:00:00").getDay()] + "）・" + a.length + " 檔"));
    c.appendChild(h("div", {class: "exr"}, a.slice(0, 10).map(item)));
    if (a.length > 10) c.appendChild(h("details", {class: "grp"}, h("summary", {}, h("span", {class: "gname"}, "其他 " + (a.length - 10) + " 檔")),
      h("div", {class: "exr", style: "padding:8px"}, a.slice(10).map(item))));
  });
  c.appendChild(tip("說明", "★＝今日候選或你追蹤的股票。除權息當天的開盤參考價會先扣掉股利，漲跌幅、停損停利要用新的參考價算。括號是現金殖利率。", "exrnote"));
  box.appendChild(c);
}

// 一句話看懂：把指標轉成圖示標籤＋一句話（總覽候選、個股頁共用）
function exrOf(code) {
  var ex = (MARKET.ov && MARKET.ov.exr) || [];
  for (var i = 0; i < ex.length; i++) if (ex[i].code === code) return ex[i];
  return null;
}
function briefOf(m) {
  var t = [], add = function (ic, txt, c) { t.push({ic: ic, t: txt, c: c || ""}); };
  if (!m) return t;
  if (m.inDisp) add("⛔", "處置中", "warn"); else if (m.riskDisp) add("⚠️", "再注意就處置", "warn"); else if (m.noticeToday) add("⚠️", "今日注意股", "warn");
  var x = exrOf(m.code);
  if (x) add("💰", md(x.d) + " 除" + (x.k || "息") + (x.cash ? " " + (+x.cash.toFixed(2)) + " 元" : ""), "warn");
  if (m.volRatio != null && m.volRatio >= 2) add("🔊", "爆量 " + m.volRatio.toFixed(1) + " 倍", "up");
  else if (m.volRatio != null && m.volRatio < 0.7) add("🔈", "量縮 " + m.volRatio.toFixed(2) + " 倍", "");
  if (m.limitUp) add("🚀", "漲停", "up");
  else if (m.boxBreak) add("🚀", "突破平台整理（" + m.boxWidth.toFixed(0) + "%）", "up");
  else if (m.breakout20) add("🚀", "突破 20 日高", "up");
  if (m.breakdown20) add("🕳️", "跌破 20 日低", "down");
  if (m.bull) add("📈", "均線多頭排列", "up"); else if (m.bear) add("📉", "均線空頭排列", "down");
  else if (m.aboveMa20 === true) add("📈", "站上月線", "up"); else if (m.aboveMa20 === false) add("📉", "在月線下", "down");
  if (m.fDays) add("🏦", "外資連" + (m.fDays > 0 ? "買 " : "賣 ") + Math.abs(m.fDays) + " 天", m.fDays > 0 ? "up" : "down");
  if (m.iDays) add("🏦", "投信連" + (m.iDays > 0 ? "買 " : "賣 ") + Math.abs(m.iDays) + " 天", m.iDays > 0 ? "up" : "down");
  if (m.rsi14 != null && m.rsi14 >= 80) add("🔥", "RSI " + Math.round(m.rsi14) + " 過熱", "warn");
  else if (m.rsi14 != null && m.rsi14 <= 20) add("🧊", "RSI " + Math.round(m.rsi14) + " 超賣", "");
  if (m.kdGold) add("✨", "KD 黃金交叉", "up"); else if (m.kdDead) add("💀", "KD 死亡交叉", "down");
  if (m.bigChg != null && Math.abs(m.bigChg) >= 0.3) add("🐳", "大戶" + (m.bigChg > 0 ? "加碼 +" : "減碼 ") + fmt1(m.bigChg) + "%", m.bigChg > 0 ? "up" : "down");
  if (m.bias20 != null && m.bias20 >= 15) add("📏", "離月線 +" + m.bias20.toFixed(0) + "% 偏高", "warn");
  return t;
}
function briefTags(tags) { return h("div", {class: "chips"}, tags.map(function (x) { return h("span", {class: "ic " + x.c}, x.ic + " " + x.t); })); }

function renderOverview() {
  var box = h("section", {class: "ovp"}), O = MARKET.ov;
  if (!O) { box.appendChild(h("p", {class: "note"}, "盤後總覽資料還沒產生。")); return box; }
  var on = subNav("ov", box, [["m", "大盤"], ["live", "盤中訊號"], ["money", "資金籌碼"], ["sec", "產業族群"]]);
  if (on("m")) { ovMarket(box, O); ovRank(box, O); ovLimitUp(box, O); ovExr(box, O); }
  if (on("live")) ovLive(box);
  if (on("money")) { ovMoney(box, O); ovFutOI(box, O); }
  if (on("sec")) { ovSecFlow(box, O); ovThemeFlow(box, O); ovSectors(box, O); ovTdcc(box, O); }
  box.appendChild(h("p", {class: "note"}, "為規則式整理，非投資建議。"));
  return box;
}


function colorNums(root) {
  // 波浪・斐波／選擇權頁：數字上色（正紅、負綠、一般數字藍粗體）
  var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  var nodes = [];
  while (walker.nextNode()) nodes.push(walker.currentNode);
  nodes.forEach(function (n) {
    if (!/[0-9]/.test(n.nodeValue) || n.parentNode.closest("svg,canvas,script")) return;
    var frag = document.createDocumentFragment(), last = 0, m;
    var re = /([+＋\-−]\s?\d[\d,]*\.?\d*%?|\d[\d,]*\.?\d*%|\d[\d,]{3,}\.?\d*)/g;
    while ((m = re.exec(n.nodeValue))) {
      frag.appendChild(document.createTextNode(n.nodeValue.slice(last, m.index)));
      var sp = document.createElement("span");
      sp.className = /^[+＋]/.test(m[0]) ? "up num" : /^[-−]/.test(m[0]) ? "down num" : "num";
      sp.textContent = m[0];
      frag.appendChild(sp);
      last = m.index + m[0].length;
    }
    if (last) { frag.appendChild(document.createTextNode(n.nodeValue.slice(last))); n.parentNode.replaceChild(frag, n); }
  });
}
// ---------- 大盤預估（美股隔夜＋斐波那契＋波浪） ----------
function olPct(x) { return x == null ? "—" : (x > 0 ? "+" : "") + Number(x).toFixed(2) + "%"; }
function olCls(x) { return x == null ? "" : x > 0 ? "up" : x < 0 ? "down" : ""; }
function renderOutlook() {
  var box = h("section", {class: "ovp"}), O = MARKET.outlook;
  box.appendChild(h("h2", {class: "ptitle"}, "大盤預估"));
  if (!O) { box.appendChild(h("p", {class: "note"}, "大盤預估資料還沒產生（等下一次 screen/extra 執行後出現）。")); return box; }
  var on = subNav("outlook", box, [["sum", "今日盤勢"], ["tech", "波浪・斐波"], ["opt", "選擇權"]]);
  var b = O.bias || {};
  var c1 = ovCard("綜合偏向：" + (b.label || "—") + "（" + (b.score > 0 ? "+" : "") + b.score + "）",
    "加權收 " + fmt1(O.taiex.close) + "（" + olPct(O.taiex.chg) + "）");
  var bar = h("div", {class: "biasbar"});
  var pct = Math.max(0, Math.min(100, (b.score + 100) / 2));
  bar.appendChild(h("i", {style: "left:" + pct + "%"}));
  c1.appendChild(bar);
  c1.appendChild(h("div", {class: "biaslab"}, h("span", {}, "偏空"), h("span", {}, "中性"), h("span", {}, "偏多")));
  c1.appendChild(h("div", {class: "vts"}, (b.notes || []).map(function (n) {
    var vix = n.indexOf("VIX") === 0, up = /[+＋]\d/.test(n), dn = /[-−]\d/.test(n);
    return vtag((up ? "▲ " : dn ? "▼ " : "") + n, vix ? (up ? "warn" : "") : up ? "up" : dn ? "down" : "", vix ? "VIX 上升＝市場比較緊張" : null); })));
  var ms = O.market_state;
  if (ms) {
    c1.appendChild(h("div", {class: "vts"}, vtag("🧭 " + ms.label, "key"), vtag("離月線 " + olPct(ms.dist20), olCls(ms.dist20)), vtag("20 日區間 " + ms.range20 + "%"), ms.sweep ? vtag("⚡ 跌破前低後收回", "warn") : null));
    c1.appendChild(tip("盤勢狀態說明", (ms.sweep ? ms.sweep.date + " 跌破前 20 日低 " + fmt1(ms.sweep.prior_low) + "（" + ms.sweep.dip_pct + "%）後收回。" : "近 3 日沒有跌破前 20 日低後收回（掃損）。") + (ms.note || ""), "mstate"));
  }
  if (PICKS && PICKS.light) c1.appendChild(lightTip(PICKS.light));
  if (on("sum") && LIVE && LIVE.preopen && LIVE.preopen.date === new Date().toLocaleDateString("en-CA", {timeZone: "Asia/Taipei"})) {
    box.appendChild(foldBox("早報", "🌅 開盤前報告", "08:45 整理，同步推 Discord", false, h("p", {class: "note", style: "white-space:pre-line;font-size:15px"}, LIVE.preopen.text)));
  }
  if (on("sum")) { box.appendChild(c1); box.appendChild(futCard()); }
  // 美股隔夜
  var usDate = ""; Object.keys(O.us || {}).forEach(function (k) { if (O.us[k].date > usDate) usDate = O.us[k].date; });
  var c2 = ovCard("美股隔夜", usDate ? "美東 " + md(usDate) + " 收盤" : ""), usMx = 0;
  Object.keys(O.us || {}).forEach(function (k) { if (k !== "^VIX") usMx = Math.max(usMx, Math.abs(O.us[k].chg || 0)); });
  var t = h("div", {class: "dvs"});
  [["^SOX", "費半"], ["^NDQ", "Nasdaq"], ["^SPX", "S&P 500"], ["TSM.US", "台積電ADR"], ["^VIX", "VIX"]].forEach(function (s) {
    var u = (O.us || {})[s[0]];
    if (!u) return;
    var vix = s[0] === "^VIX", rw = divRow(s[1], u.chg, vix ? 15 : Math.max(usMx, 1), null, vix ? olCls(-u.chg) : null);
    rw.firstChild.appendChild(h("div", {class: "tag"}, fmt1(u.close))); rw.lastChild.appendChild(h("div", {class: "tag"}, "5日 " + olPct(u.chg5)));
    t.appendChild(rw);
  });
  if (O.night_chg != null) t.appendChild(divRow("台指夜盤", O.night_chg, Math.max(usMx, 1)));
  c2.appendChild(t);
  var sox = soxChart((O.us || {})["^SOX"] && O.us["^SOX"].series); if (sox) c2.appendChild(sox);
  c2.appendChild(tip("美股大跌時台股怎麼走", "近兩年統計：費半單日跌逾 2% 時，台股隔日平均 −1.55%、81% 收跌；S&P 跌逾 2% 時平均 −2.82%。資料是 Yahoo Finance 日收盤；台指夜盤收盤後更新。VIX 上升代表市場緊張，所以用綠色，刻度也跟其他列不同。", "usnote"));
  if (on("sum")) box.appendChild(c2);
  // 選擇權策略建議
  var op = O.options;
  if (op) {
    var c5 = ovCard("選擇權策略建議", "依綜合偏向＋波浪＋斐波那契共振；TXO 台指選擇權");
    if ((op.context || []).length) c5.appendChild(tip("依據：波動率、未平倉", op.context.map(function (s) { return h("p", {}, "・" + s); }), "optctx"));
    (op.plans || []).forEach(function (p) {
      c5.appendChild(h("h4", {}, p.name));
      var lc = h("div", {class: "chips"});
      (p.legs || []).forEach(function (l) {
        lc.appendChild(h("span", {class: "chip"}, (l.side === "buy" ? "買 " : "賣 ") + Math.round(l.strike) + (l.cp === "P" ? " Put" : " Call") + (l.premium != null ? "（" + l.premium + "點）" : "")));
      });
      c5.appendChild(lc);
      c5.appendChild(h("canvas", {class: "chart", "data-payoff": JSON.stringify({legs: p.legs || []})}));
      var st = h("div", {class: "chips"});
      if (p.payoff) {
        st.appendChild(h("span", {class: "chip"}, "最大獲利 " + p.payoff.max_profit + " 點"));
        st.appendChild(h("span", {class: "chip"}, "最大損失 " + Math.abs(p.payoff.max_loss) + " 點"));
        if (p.payoff.breakeven) st.appendChild(h("span", {class: "chip"}, "損益兩平 " + fmt1(p.payoff.breakeven)));
        st.appendChild(h("span", {class: "chip"}, "淨權利金 " + p.payoff.net_premium + " 點"));
      } else {
        var ks = (p.legs || []).map(function (l) { return l.strike; });
        var buyLeg = (p.legs || []).filter(function (l) { return l.side === "buy"; })[0];
        if (ks.length >= 2) st.appendChild(h("span", {class: "chip"}, "最大獲利：價差寬 " + Math.round(Math.max.apply(null, ks) - Math.min.apply(null, ks)) + " 點（扣權利金）"));
        st.appendChild(h("span", {class: "chip"}, "最大損失：" + p.max_loss));
        if (buyLeg) st.appendChild(h("span", {class: "chip"}, "損益兩平≈" + fmt1(buyLeg.strike) + "（未計權利金）"));
        st.appendChild(h("span", {class: "chip"}, "損益圖未計權利金"));
      }
      c5.appendChild(st);
      c5.appendChild(h("p", {class: "note"}, h("b", {}, "❌ 失效點："), p.invalid));
      c5.appendChild(tip("為什麼、怎麼出場", [h("p", {}, p.why), (p.profit || []).map(function (s) { return h("p", {}, "・" + s); })], "opt" + p.name));
    });
    c5.appendChild(h("p", {class: "note"}, op.note || ""));
  }
  // 波浪預測（獨立卡：圖＋浪表＋下一浪目標＋多尺度一致性）
  var c3 = ovCard("波浪預測", "加權指數日收盤；自動判讀僅供參考");
  var cv = h("div", {class: "tvchart"});
  c3.appendChild(cv);
  if (O.state) c3.appendChild(tip("判讀", O.state, "wvstate"));
  var imp = O.wave && O.wave.impulse;
  if (imp) {
    var wt = h("table", {class: "irk"}, h("tr", {}, h("th", {}, "浪"), h("th", {}, "日期"), h("th", {}, "點位")));
    imp.points.forEach(function (p) { wt.appendChild(h("tr", {}, h("td", {}, p.label === "0" ? "起點" : "第" + p.label + "浪"), h("td", {}, p.date), h("td", {}, fmt1(p.price)))); });
    var corr = O.wave.correction;
    if (corr) {
      wt.appendChild(h("tr", {}, h("td", {}, "A"), h("td", {}, corr.a_end.date), h("td", {}, fmt1(corr.a_end.price))));
      if (corr.b_end) wt.appendChild(h("tr", {}, h("td", {}, "B（回檔 " + Math.round(corr.b_end.retr * 100) + "%）"), h("td", {}, corr.b_end.date), h("td", {}, fmt1(corr.b_end.price))));
      if (corr.c_end) wt.appendChild(h("tr", {}, h("td", {}, "C"), h("td", {}, corr.c_end.date), h("td", {}, fmt1(corr.c_end.price))));
    }
    c3.appendChild(miniFold("各浪日期與點位", h("div", {class: "wrap"}, wt)));
    var num = function (t, c) { return h("b", {style: "color:" + c}, t); };
    var scoreCls = imp.score >= 0.7 ? "#2b8a3e" : imp.score >= 0.5 ? "#f08c00" : "#e03131";
    c3.appendChild(tip("浪的比率", h("p", {}, "第2浪回檔 ", num(Math.round(imp.ratios.w2_retr * 100) + "%", "#1c7ed6"),
      "、第3浪＝第1浪×", num(imp.ratios.w3_w1, "#9775fa"), "、第4浪回檔 ", num(Math.round(imp.ratios.w4_retr * 100) + "%", "#20bfa5"),
      "、第5浪＝第1浪×", num(imp.ratios.w5_w1, "#f08c00"), "（貼合度 ", num(imp.score, scoreCls), "）"), "wvratio"));
  }
  var wf = O.wave_forecast;
  if (wf) {
    c3.appendChild(h("h4", {}, "下一浪預測（多尺度 " + (wf.agree || "") + "）"));
    if ((wf.targets || []).length) {
      var tt = h("div", {class: "dvs"}), far = function (t) { return (t.price / O.taiex.close - 1) * 100; }, tmx = Math.max.apply(null, wf.targets.map(function (t) { return Math.abs(far(t)); }));
      wf.targets.forEach(function (t) { var r = divRow(t.label, far(t), tmx, fmt1(t.price)); r.lastChild.appendChild(h("div", {class: "tag"}, "距現價 " + olPct(far(t)))); tt.appendChild(r); });
      c3.appendChild(tt);
    }
    if ((wf.lines || []).length) c3.appendChild(tip("確認與失效條件", wf.lines.map(function (s) { return h("p", {}, "・" + s); }), "wvlines"));
    if ((wf.scales || []).length) {
      c3.appendChild(h("div", {class: "vts"}, wf.scales.map(function (s) {
        return s.found ? h("span", {class: "vt wrap " + (s.up ? "up" : "down")}, (s.up ? "▲ " : "▼ ") + Math.round(s.pct * 100) + "% " + s.state) : vtag(Math.round(s.pct * 100) + "% 無合格五波", "nd");
      })));
    }
  }
  // 斐波那契數列（獨立卡：共振區階梯圖＋回測可信度）
  var ff = O.fib_forecast;
  var c4 = ovCard("斐波那契數列", "三錨點回檔共振區：重疊處支撐壓力較強");
  var fibCv = h("div", {class: "tvchart", id: "fibcv"});
  c4.appendChild(fibCv);

  if (ff && (ff.zones || []).length) {
    var supZ = ff.zones.filter(function (z) { return z.mid < O.taiex.close; }).pop();
    var resZ = ff.zones.filter(function (z) { return z.mid > O.taiex.close; })[0];
    var lvRow = function (lab, z, col) {
      return h("div", {class: "lvrow", style: "border-left:5px solid " + col},
        h("span", {class: "lvlab", style: "color:" + col}, lab),
        h("b", {class: "lvnum"}, fmt1(z.mid)),
        h("span", {class: z.dist >= 0 ? "up" : "down"}, olPct(z.dist)),
        z.strong ? h("span", {class: "badge leader"}, "★ 強共振") : null);
    };
    if (resZ) c4.appendChild(lvRow("🔴 壓力", resZ, "var(--up)"));
    if (supZ) c4.appendChild(lvRow("🟢 支撐", supZ, "var(--down)"));
    (ff.ladder || []).forEach(function (s) {
      var icon = s.indexOf("守住") === 0 ? "🛡️" : s.indexOf("跌破") === 0 ? "⚠️" : s.indexOf("突破") === 0 ? "🚀" : "・";
      c4.appendChild(h("div", {class: "lvrow scen"}, h("span", {}, icon), h("span", {}, s)));
    });
  }
  if (on("tech")) { box.appendChild(c4); box.appendChild(c3); }
  if (on("opt")) box.appendChild(typeof c5 !== "undefined" && c5 ? c5 : h("p", {class: "note"}, "今天沒有選擇權策略建議。"));
  if (!on("sum")) colorNums(box);
  if (!on("sum")) box.appendChild(h("p", {class: "note"}, "波浪為程式自動數浪（多尺度 zigzag＋規則檢查），可能與人工判讀不同；斐波那契與波浪是機率工具不是預言，請搭配停損紀律。"));
  requestAnimationFrame(function () { if (on("tech")) { drawOutlookTV(cv, O); drawFibTV(fibCv, O); } if (on("opt")) drawPayoffs(O); });
  return box;
}

function tvOpts(hgt) {
  return { height: hgt || 280, layout: { background: { color: "transparent" }, textColor: "#6b7280", fontSize: 11 },
    grid: { vertLines: { color: "rgba(128,128,128,0.10)" }, horzLines: { color: "rgba(128,128,128,0.10)" } },
    rightPriceScale: { borderColor: "rgba(128,128,128,0.25)" }, timeScale: { borderColor: "rgba(128,128,128,0.25)", timeVisible: true },
    crosshair: { mode: 0 }, handleScroll: { vertTouchDrag: false } };
}
function maOf(arr, n) { var out = []; for (var i = 0; i < arr.length; i++) { if (i < n - 1) continue; var s = 0; for (var j = i - n + 1; j <= i; j++) s += arr[j]; out.push(s / n); } return out; }


function zigzagIdx(closes, pct) {
  var piv = [], hi = 0, lo = 0, dir = 0;
  for (var i = 1; i < closes.length; i++) {
    if (closes[i] > closes[hi]) hi = i;
    if (closes[i] < closes[lo]) lo = i;
    if (dir <= 0 && closes[i] >= closes[lo] * (1 + pct)) { piv.push(lo); dir = 1; hi = i; }
    else if (dir >= 0 && closes[i] <= closes[hi] * (1 - pct)) { piv.push(hi); dir = -1; lo = i; }
  }
  piv.push(dir >= 0 ? hi : lo);
  return piv.filter(function (v, i, a) { return i === 0 || v !== a[i - 1]; });
}
function fitLine(pts) {
  var n = pts.length; if (n < 2) return null;
  var sx = 0, sy = 0, sxx = 0, sxy = 0;
  pts.forEach(function (p) { sx += p[0]; sy += p[1]; sxx += p[0] * p[0]; sxy += p[0] * p[1]; });
  var d = n * sxx - sx * sx; if (!d) return null;
  var m = (n * sxy - sx * sy) / d, b = (sy - m * sx) / n;
  return {m: m, b: b};
}
function autoTrend(closes) {
  var piv = zigzagIdx(closes, 0.04);
  var highs = [], lows = [];
  piv.forEach(function (idx, k) {
    var isHigh = (k === 0) ? closes[piv[1]] < closes[idx] : closes[idx] > closes[piv[k - 1]];
    (isHigh ? highs : lows).push([idx, closes[idx]]);
  });
  var up = fitLine(highs.slice(-3)), dn = fitLine(lows.slice(-3));
  var res = {up: up, dn: dn, highs: highs, lows: lows, triangle: null};
  if (up && dn && up.m < 0 && dn.m > 0) {
    var apexX = (dn.b - up.b) / (up.m - dn.m);
    var last = closes.length - 1;
    if (apexX > last) {
      var height = Math.abs((up.m * highs[highs.length - 1][0] + up.b) - (dn.m * lows[lows.length - 1][0] + dn.b));
      res.triangle = {apexIn: Math.round(apexX - last), height: Math.round(height), upTarget: Math.round(closes[last] + height), dnTarget: Math.round(closes[last] - height)};
    }
  }
  return res;
}
function bollinger(closes, n, k) {
  var mid = [], up = [], dn = [];
  for (var i = 0; i < closes.length; i++) {
    if (i < n - 1) { mid.push(null); up.push(null); dn.push(null); continue; }
    var s2 = 0, j;
    for (j = i - n + 1; j <= i; j++) s2 += closes[j];
    var mean = s2 / n, v = 0;
    for (j = i - n + 1; j <= i; j++) v += (closes[j] - mean) * (closes[j] - mean);
    var sd = Math.sqrt(v / n);
    mid.push(mean); up.push(mean + k * sd); dn.push(mean - k * sd);
  }
  return {mid: mid, up: up, dn: dn};
}
function tvDrawing(chart, series, box, key) {   // 趨勢線／BBAND 按鈕（自動畫，不提供手繪）
  var oldBar = box.parentNode.querySelector(".tvdraw-bar-" + key);
  if (oldBar) oldBar.remove();
  var bar = h("div", {class: "chips tvdraw-bar-" + key, style: "margin-top:6px"});
  var autoState = {trend: true, bb: false, series: []};
  var infoLine = h("p", {class: "note", style: "width:100%"});
  var clearAuto = function () { autoState.series.forEach(function (x) { try { chart.removeSeries(x); } catch (e) {} }); autoState.series = []; };
  var trendBtn = h("button", {class: "chip btn on", onclick: function () {
    autoState.trend = !autoState.trend;
    trendBtn.classList.toggle("on", autoState.trend);
    clearAuto();
    if (!autoState.trend) { infoLine.textContent = ""; if (autoState.bb) drawBB(); return; }
    var D = window.__tvData && window.__tvData[key];
    if (!D) return;
    var at = autoTrend(D.closes), last = D.closes.length - 1;
    var mk = function (fit, color, pts) {
      if (!fit || !pts.length) return;
      var s2 = chart.addLineSeries({ color: color, lineWidth: 3, lineStyle: 0, priceLineVisible: false, lastValueVisible: false });
      var x0 = pts[0][0], data = [];
      for (var i = x0; i <= last; i++) data.push({ time: D.dates[i], value: Math.round((fit.m * i + fit.b) * 10) / 10 });
      var seg = chart.addLineSeries({ color: color, lineWidth: 4, lineStyle: 0, priceLineVisible: false, lastValueVisible: false });
      seg.setData(pts.map(function (p) { return { time: D.dates[p[0]], value: Math.round(p[1] * 10) / 10 }; }).concat([{ time: D.dates[last], value: Math.round((fit.m * last + fit.b) * 10) / 10 }]));
      autoState.series.push(seg);
      s2.setData(data);
      s2.setMarkers(pts.map(function (p) { return { time: D.dates[p[0]], position: color === "#e03131" ? "aboveBar" : "belowBar", color: color, shape: "circle", size: 1 }; }));
      autoState.series.push(s2);
    };
    mk(at.up, "#e03131", at.highs.slice(-4));
    mk(at.dn, "#2b8a3e", at.lows.slice(-4));
    if (at.triangle) {
      var futDates = [], d0 = new Date(D.dates[last] + "T00:00:00");
      while (futDates.length < at.triangle.apexIn) { d0.setDate(d0.getDate() + 1); if (d0.getDay() !== 0 && d0.getDay() !== 6) futDates.push(d0.toISOString().slice(0, 10)); }
      var apexT = futDates[futDates.length - 1], apexV = Math.round((at.up.m * (last + at.triangle.apexIn) + at.up.b) * 10) / 10;
      var extLine = function (fit, pts, color) {
        var s3 = chart.addLineSeries({ color: color, lineWidth: 1, lineStyle: 2, priceLineVisible: false, lastValueVisible: false });
        s3.setData([{ time: D.dates[last], value: Math.round((fit.m * last + fit.b) * 10) / 10 }, { time: apexT, value: apexV }]);
        autoState.series.push(s3);
      };
      extLine(at.up, at.highs, "#e03131");
      extLine(at.dn, at.lows, "#2b8a3e");
      var tgt = chart.addLineSeries({ color: "#9775fa", lineWidth: 1, lineStyle: 2, priceLineVisible: true, lastValueVisible: true, title: "突破目標" });
      tgt.setData([{ time: apexT, value: at.triangle.upTarget }]);
      autoState.series.push(tgt);
      var tgt2 = chart.addLineSeries({ color: "#9775fa", lineWidth: 1, lineStyle: 2, priceLineVisible: true, lastValueVisible: true, title: "跌破目標" });
      tgt2.setData([{ time: apexT, value: at.triangle.dnTarget }]);
      autoState.series.push(tgt2);
    }
    var msgs = [];
    if (at.up) msgs.push("上緣壓力線（近3個高點）");
    if (at.dn) msgs.push("下緣支撐線（近3個低點）");
    if (at.triangle) msgs.push("三角收斂：約 " + at.triangle.apexIn + " 個交易日後收斂至尖端；突破上看 " + at.triangle.upTarget.toLocaleString() + "、跌破下看 " + at.triangle.dnTarget.toLocaleString());
    infoLine.textContent = msgs.join("；");
    if (autoState.bb) drawBB();
  }}, "趨勢線");
  var drawBB = function () {
    var D = window.__tvData && window.__tvData[key];
    if (!D) return;
    var bb = bollinger(D.closes, 20, 2);
    [["up", "#f08c00"], ["dn", "#f08c00"], ["mid", "#868e96"]].forEach(function (cfg) {
      var s2 = chart.addLineSeries({ color: cfg[1], lineWidth: 1, lineStyle: cfg[0] === "mid" ? 2 : 0, priceLineVisible: false, lastValueVisible: false });
      var data = [];
      bb[cfg[0]].forEach(function (v, i) { if (v != null) data.push({ time: D.dates[i], value: Math.round(v * 10) / 10 }); });
      s2.setData(data); autoState.series.push(s2);
    });
  };
  var bbBtn = h("button", {class: "chip btn", onclick: function () {
    autoState.bb = !autoState.bb;
    bbBtn.classList.toggle("on", autoState.bb);
    clearAuto();
    if (autoState.trend) trendBtn.onclick();
    else if (autoState.bb) drawBB();
  }}, "BBAND");
  bar.appendChild(trendBtn);
  bar.appendChild(bbBtn);

  bar.appendChild(infoLine);
  box.parentNode.insertBefore(bar, box.nextSibling);
  setTimeout(function () { if (!window.__tvCharts || window.__tvCharts[key] !== chart) return; autoState.trend = false; trendBtn.onclick(); }, 80);
}
function tvKill(key) { if (window.__tvCharts && window.__tvCharts[key]) { try { window.__tvCharts[key].remove(); } catch (e) {} delete window.__tvCharts[key]; } }
function tvKeep(key, chart) { window.__tvCharts = window.__tvCharts || {}; window.__tvCharts[key] = chart; }
function drawOutlookTV(box, O) {
  if (!box) return;
  tvKill("wave");
  if (!window.LightweightCharts) { var cv = document.createElement("canvas"); cv.className = "olchart"; box.appendChild(cv); drawOutlook(cv, O); return; }
  var dates = (O.series && O.series.dates) || [], closes = (O.series && O.series.closes) || [];
  if (!dates.length) return;
  var chart = LightweightCharts.createChart(box, tvOpts(280)); tvKeep("wave", chart);
  var price = chart.addLineSeries({ color: "#2563eb", lineWidth: 2, priceLineVisible: true, lastValueVisible: true });
  price.setData(dates.map(function (d, i) { return { time: d, value: closes[i] }; }));
  [[20, "#4287f5"], [60, "#20bfa5"], [120, "#9775fa"]].forEach(function (mn) {
    var ma = maOf(closes, mn[0]);
    var s2 = chart.addLineSeries({ color: mn[1], lineWidth: 1, priceLineVisible: false, lastValueVisible: false });
    s2.setData(ma.map(function (v, i) { return { time: dates[i + mn[0] - 1], value: Math.round(v * 10) / 10 }; }));
  });
  var markers = [], imp = O.wave && O.wave.impulse, corr = O.wave && O.wave.correction;
  if (imp) {
    var ls = chart.addLineSeries({ color: "#e03131", lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
    ls.setData(imp.points.map(function (p) { return { time: p.date, value: p.price }; }));
    imp.points.forEach(function (p) { markers.push({ time: p.date, position: "aboveBar", color: "#1c7ed6", shape: "circle", text: p.label }); });
  }
  if (corr) {
    var pts = [{ time: imp.points[5].date, value: imp.points[5].price }, { time: corr.a_end.date, value: corr.a_end.price }];
    if (corr.b_end) pts.push({ time: corr.b_end.date, value: corr.b_end.price });
    if (corr.c_end) pts.push({ time: corr.c_end.date, value: corr.c_end.price });
    var cs = chart.addLineSeries({ color: "#f08c00", lineWidth: 2, priceLineVisible: false, lastValueVisible: false });
    cs.setData(pts);
    markers.push({ time: corr.a_end.date, position: "belowBar", color: "#f08c00", shape: "circle", text: "A" });
    if (corr.b_end) markers.push({ time: corr.b_end.date, position: "aboveBar", color: "#f08c00", shape: "circle", text: "B" });
    if (corr.c_end) markers.push({ time: corr.c_end.date, position: "belowBar", color: "#f08c00", shape: "circle", text: "C" });
  }
  markers.sort(function (a, b) { return a.time < b.time ? -1 : 1; });
  price.setMarkers(markers);
  chart.timeScale().fitContent();
  window.__tvData = window.__tvData || {}; window.__tvData.wave = {dates: dates, closes: closes};
  tvDrawing(chart, price, box, "wave");
}
function drawFibTV(box, O) {
  if (!box) return;
  tvKill("fib");
  if (!window.LightweightCharts) { var cv = document.createElement("canvas"); cv.className = "chart"; box.appendChild(cv); drawFibLadder(cv, O); return; }
  var dates = (O.series && O.series.dates) || [], closes = (O.series && O.series.closes) || [];
  if (!dates.length) return;
  box.innerHTML = "";
  var chart = LightweightCharts.createChart(box, tvOpts(280)); tvKeep("fib", chart);
  var price = chart.addLineSeries({ color: "#2563eb", lineWidth: 2, priceLineVisible: true, lastValueVisible: true });
  price.setData(dates.map(function (d, i) { return { time: d, value: closes[i] }; }));
  var colors = { "0.236": "#e03131", "0.382": "#f08c00", "0.500": "#2b8a3e", "0.618": "#0ca678", "0.786": "#1c7ed6" };
  var cur = O.taiex.close, ff = O.fib_forecast || {}, showAll = !!state.fibAll;
  ((O.fib || {}).retr || []).forEach(function (r) {
    var key = r.ratio.toFixed(3);
    if (!showAll && key !== "0.382" && key !== "0.500") return;
    price.createPriceLine({ price: r.price, color: colors[key] || "#888", lineWidth: 1, lineStyle: 0, axisLabelVisible: true, title: key });
  });
  var zones = (ff.zones || []).slice().sort(function (a, b) { return Math.abs(a.mid - cur) - Math.abs(b.mid - cur); });
  var picked = zones;
  if (!showAll) {
    var below = zones.filter(function (z) { return z.mid < cur; })[0];
    var above = zones.filter(function (z) { return z.mid >= cur; })[0];
    picked = [below, above].filter(Boolean);
  }
  picked.forEach(function (z) {
    var sup = z.mid < cur;
    price.createPriceLine({ price: z.mid, color: sup ? "#2b8a3e" : "#e03131", lineWidth: 2, lineStyle: 2, axisLabelVisible: true, title: (sup ? "支撐 " : "壓力 ") + Math.round(z.mid).toLocaleString() + (z.n >= 2 ? "★" : "") });
  });
  chart.timeScale().fitContent();
  window.__tvFib = { chart: chart, price: price };
  try { chart.timeScale().setVisibleRange({ from: dates[Math.max(0, dates.length - 500)], to: dates[dates.length - 1] }); } catch (e) {}
  window.__tvData = window.__tvData || {}; window.__tvData.fib = {dates: dates, closes: closes};
  tvDrawing(chart, price, box, "fib");
}
function drawOutlook(cv, O) {
  cv.style.height = "340px";
  var dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  if (!W || !H) return;
  cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
  var g = cv.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  var mute = css("--mute", "#888"), up = css("--up", "#e03131"), acc = css("--accent", "#1c7ed6");
  var dates = O.series.dates, closes = O.series.closes, n = closes.length;
  var lo = Math.min.apply(null, closes), hi = Math.max.apply(null, closes);
  var pad = (hi - lo) * 0.05 || 100; lo -= pad; hi += pad;
  var padL = 6, padR = 82, padT = 10, padB = 20;
  var x = function (i) { return padL + i / (n - 1) * (W - padL - padR); };
  var y = function (v) { return padT + (hi - v) / (hi - lo) * (H - padT - padB); };
  g.font = "11px Inter,'PingFang TC','Microsoft JhengHei','Noto Sans TC',sans-serif"; g.textBaseline = "middle";
  // 斐波那契線
  ((O.fib || {}).retr || []).forEach(function (r) {
    if (r.price < lo || r.price > hi) return;
    var yy = Math.round(y(r.price)) + 0.5;
    g.strokeStyle = acc; g.globalAlpha = 0.45; g.setLineDash([4, 3]);
    g.beginPath(); g.moveTo(padL, yy); g.lineTo(W - padR, yy); g.stroke();
    g.setLineDash([]); g.globalAlpha = 1; g.fillStyle = acc; g.textAlign = "right";
    g.fillText((r.ratio * 100).toFixed(1) + "% " + Math.round(r.price), W - 2, yy);
  });
  // 價格軸（避開斐波那契標籤，避免重疊）
  g.fillStyle = mute;
  var fibYs = ((O.fib || {}).retr || []).filter(function (r) { return r.price >= lo && r.price <= hi; }).map(function (r) { return y(r.price); });
  for (var i = 0; i <= 4; i++) {
    var v = lo + (hi - lo) * i / 4, yy = y(v);
    if (fibYs.some(function (fy) { return Math.abs(fy - yy) < 12; })) continue;
    g.fillText(Math.round(v), W - padR + 4, yy);
  }
  // 河流圖：MA20/60/120 帶狀填色（趨勢河流）
  var ma = function (p) { var out = [], s = 0; for (var i = 0; i < n; i++) { s += closes[i]; if (i >= p) s -= closes[i - p]; out.push(i >= p - 1 ? s / p : null); } return out; };
  var band = function (a, b, color) {
    g.fillStyle = color; g.beginPath(); var started = false;
    for (var i = 0; i < n; i++) { if (a[i] == null || b[i] == null) continue; if (!started) { g.moveTo(x(i), y(a[i])); started = true; } else g.lineTo(x(i), y(a[i])); }
    for (var j = n - 1; j >= 0; j--) { if (a[j] == null || b[j] == null) continue; g.lineTo(x(j), y(b[j])); }
    g.closePath(); g.fill();
  };
  var m20 = ma(20), m60 = ma(60), m120 = ma(120);
  band(m60, m120, "rgba(32,191,165,0.20)");
  band(m20, m60, "rgba(66,135,245,0.22)");
  [["#4287f5", m20], ["#20bfa5", m60], ["#9775fa", m120]].forEach(function (pr) {
    g.strokeStyle = pr[0]; g.lineWidth = 1.2; g.beginPath(); var st = false;
    pr[1].forEach(function (v, i) { if (v == null) return; if (!st) { g.moveTo(x(i), y(v)); st = true; } else g.lineTo(x(i), y(v)); });
    g.stroke();
  });
  // 收盤線
  g.strokeStyle = "#2563eb"; g.lineWidth = 2; g.beginPath();
  closes.forEach(function (c, i) { if (i === 0) g.moveTo(x(i), y(c)); else g.lineTo(x(i), y(c)); });
  g.stroke();
  // 波浪折線（推動紅、修正橘）
  var seg = function (pts, color) {
    if (!pts || pts.length < 2) return;
    g.strokeStyle = color; g.lineWidth = 2.4; g.beginPath(); var st = false;
    pts.forEach(function (p) { var idx = dates.indexOf(p.date); if (idx < 0) return; if (!st) { g.moveTo(x(idx), y(p.price)); st = true; } else g.lineTo(x(idx), y(p.price)); });
    g.stroke();
  };
  var _imp = O.wave && O.wave.impulse, _corr = O.wave && O.wave.correction;
  if (_imp) seg(_imp.points, "#e03131");
  if (_corr) seg([_imp ? _imp.points[5] : null, _corr.a_end, _corr.b_end, _corr.c_end].filter(Boolean), "#f08c00");
  // 波浪標籤
  var imp = O.wave && O.wave.impulse, corr = O.wave && O.wave.correction;
  var marks = [];
  if (imp) imp.points.forEach(function (p) { marks.push([p.date, p.price, p.label]); });
  if (corr) {
    marks.push([corr.a_end.date, corr.a_end.price, "A"]);
    if (corr.b_end) marks.push([corr.b_end.date, corr.b_end.price, "B"]);
    if (corr.c_end) marks.push([corr.c_end.date, corr.c_end.price, "C"]);
  }
  g.textAlign = "center";
  var placedL = [];
  marks.forEach(function (m, mi) {
    var idx = dates.indexOf(m[0]);
    if (idx < 0) return;
    var xx = x(idx), yy = y(m[1]);
    g.fillStyle = up; g.beginPath(); g.arc(xx, yy, 3.5, 0, 7); g.fill();
    g.font = "bold 12px Inter,'PingFang TC','Microsoft JhengHei','Noto Sans TC',sans-serif";
    var tw = g.measureText(m[2]).width + 8;
    xx = Math.min(Math.max(xx, tw / 2 + 2), W - padR - tw / 2 - 2);
    var cands = [[xx, yy - 17], [xx, yy + 17], [xx - 18, yy - 17], [xx + 18, yy + 17], [xx - 18, yy + 17], [xx + 18, yy - 17], [xx, yy - 34], [xx, yy + 34], [xx - 30, yy], [xx + 30, yy], [xx - 30, yy - 30], [xx + 30, yy + 30]];
    var pick = cands[0];
    for (var ci = 0; ci < cands.length; ci++) {
      var cx = Math.min(Math.max(cands[ci][0], tw / 2 + 2), W - padR - tw / 2 - 2), cy = Math.min(Math.max(cands[ci][1], 10), H - padB - 4);
      var hit = placedL.some(function (q) { return Math.abs(q[0] - cx) < (q[2] + tw) / 2 + 3 && Math.abs(q[1] - cy) < 17; });
      pick = [cx, cy];
      if (!hit) break;
    }
    placedL.push([pick[0], pick[1], tw]);
    g.fillStyle = "rgba(255,255,255,0.92)"; g.fillRect(pick[0] - tw / 2, pick[1] - 8, tw, 16);
    g.strokeStyle = "#1c7ed6"; g.lineWidth = 0.8; g.strokeRect(pick[0] - tw / 2, pick[1] - 8, tw, 16);
    g.fillStyle = "#1c7ed6"; g.fillText(m[2], pick[0], pick[1]);
    g.font = "11px Inter,'PingFang TC','Microsoft JhengHei','Noto Sans TC',sans-serif";
  });
  // 日期軸
  g.fillStyle = mute;
  for (var j = 0; j < 4; j++) { var k = Math.round((n - 1) * j / 3); g.fillText((dates[k] || "").slice(2), Math.min(Math.max(x(k), 26), W - padR - 24), H - padB / 2 + 2); }
}
function drawFibLadder(cv, O) {
  if (!cv) return;
  var dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = 260;
  if (!W) return;
  cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); cv.style.height = H + "px";
  var g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  var cur = O.taiex.close, ff = O.fib_forecast || {};
  var closes = (O.series && O.series.closes) || [];
  var view = closes.slice(-140), n = view.length;
  var retr = ((O.fib || {}).retr || []);
  var zones = (ff.zones || []);
  var lo = Math.min.apply(null, view.concat(retr.map(function (r) { return r.price; })).concat([cur]));
  var hi = Math.max.apply(null, view.concat(retr.map(function (r) { return r.price; })).concat([cur]));
  var pad = (hi - lo) * 0.04 || 100; lo -= pad; hi += pad;
  var padL = 6, padR = 118, padT = 12, padB = 16;
  var x = function (i) { return padL + i / (n - 1) * (W - padL - padR); };
  var y = function (v) { return padT + (hi - v) / (hi - lo) * (H - padT - padB); };
  g.font = "11px Inter,'PingFang TC','Microsoft JhengHei','Noto Sans TC',sans-serif"; g.textBaseline = "middle";
  // 共振區色帶：壓力紅、支撐綠
  zones.forEach(function (z) {
    var sup = z.mid < cur;
    g.fillStyle = sup ? "rgba(43,138,62,0.13)" : "rgba(224,49,49,0.11)";
    g.fillRect(padL, y(z.hi), W - padL - padR, Math.max(y(z.lo) - y(z.hi), 3));
  });
  // 價格軸
  g.fillStyle = "rgba(128,128,128,0.9)"; g.textAlign = "left";
  var fibYs2 = retr.map(function (r) { return y(r.price); });
  for (var i = 0; i <= 4; i++) { var v = lo + (hi - lo) * i / 4, vy = y(v); if (fibYs2.some(function (fy) { return Math.abs(fy - vy) < 13; })) continue; g.fillText(Math.round(v).toLocaleString(), W - padR + 52, vy); }
  // 走勢線
  g.strokeStyle = "#2563eb"; g.lineWidth = 1.8; g.beginPath();
  view.forEach(function (c, i) { if (i === 0) g.moveTo(x(i), y(c)); else g.lineTo(x(i), y(c)); });
  g.stroke();
  // 斐波那契線（TV 風格：每條不同顏色＋右側標籤）
  var colors = {"0.236": "#e03131", "0.382": "#f08c00", "0.500": "#2b8a3e", "0.618": "#0ca678", "0.786": "#1c7ed6"};
  retr.forEach(function (r) {
    if (r.price < lo || r.price > hi) return;
    var key = r.ratio.toFixed(3), col = colors[key] || "#888";
    var yy = y(r.price);
    g.strokeStyle = col; g.lineWidth = 1.4; g.beginPath(); g.moveTo(padL, yy); g.lineTo(W - padR, yy); g.stroke();
    g.fillStyle = col; g.textAlign = "left";
    var ly2 = Math.abs(yy - y(cur)) < 15 ? yy + 15 : yy;
    g.fillText(key + " (" + Math.round(r.price).toLocaleString() + ")", W - padR + 4, ly2);
  });
  // 現價標籤
  var cy = y(cur);
  g.strokeStyle = "#2563eb"; g.setLineDash([4, 3]); g.beginPath(); g.moveTo(padL, cy); g.lineTo(W - padR, cy); g.stroke(); g.setLineDash([]);
  g.fillStyle = "#2563eb"; g.fillRect(W - padR + 2, cy - 9, 48, 18);
  g.fillStyle = "#fff"; g.textAlign = "center"; g.font = "bold 11px Inter,'PingFang TC','Microsoft JhengHei','Noto Sans TC',sans-serif";
  g.fillText(Math.round(cur).toLocaleString(), W - padR + 26, cy);
}
function drawPayoffs(O) {
  document.querySelectorAll("canvas[data-payoff]").forEach(function (cv) {
    var plan = JSON.parse(cv.getAttribute("data-payoff"));
    var legs = plan.legs || []; if (!legs.length) return;
    var dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = 165;
    if (!W) return;
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); cv.style.height = H + "px";
    var g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
    var spot = O.taiex.close, lo = spot * 0.88, hi = spot * 1.12;
    var pay = function (s) {
      var v = 0;
      legs.forEach(function (l) {
        var iv = l.cp === "P" ? Math.max(l.strike - s, 0) : Math.max(s - l.strike, 0);
        var prem = l.premium || 0;
        v += l.side === "buy" ? iv - prem : prem - iv;
      });
      return v;
    };
    var vals = [], mn = 1e18, mx = -1e18;
    for (var i = 0; i <= 100; i++) { var s = lo + (hi - lo) * i / 100, v = pay(s); vals.push([s, v]); mn = Math.min(mn, v); mx = Math.max(mx, v); }
    var pad = (mx - mn) * 0.15 || 10; mn -= pad; mx += pad;
    var padL = 6, padR = 6, padT = 16, padB = 40;
    var x = function (s) { return padL + (s - lo) / (hi - lo) * (W - padL - padR); };
    var y = function (v) { return padT + (mx - v) / (mx - mn) * (H - padT - padB); };
    g.font = "10px Inter,'PingFang TC','Microsoft JhengHei','Noto Sans TC',sans-serif"; g.textBaseline = "middle";
    g.strokeStyle = "rgba(128,128,128,0.5)"; g.lineWidth = 1;
    g.beginPath(); g.moveTo(padL, y(0)); g.lineTo(W - padR, y(0)); g.stroke();
    g.beginPath();
    vals.forEach(function (p, i) { if (i === 0) g.moveTo(x(p[0]), y(p[1])); else g.lineTo(x(p[0]), y(p[1])); });
    g.strokeStyle = "#2563eb"; g.lineWidth = 2; g.stroke();
    g.lineTo(x(hi), y(0)); g.lineTo(x(lo), y(0)); g.closePath();
    g.fillStyle = "rgba(37,99,235,0.12)"; g.fill();
    var marks = [{s: spot, label: "現價", color: "#2563eb"}];
    legs.forEach(function (l) { marks.push({s: l.strike, label: (l.side === "buy" ? "買" : "賣") + Math.round(l.strike), color: l.side === "buy" ? "#2b8a3e" : "#e03131"}); });
    marks.sort(function (a, b) { return a.s - b.s; });
    var placed = [];
    marks.forEach(function (m) {
      if (m.s < lo || m.s > hi) return;
      var mx = x(m.s), tw = g.measureText(m.label).width + 6, row = 0;
      while (placed.some(function (q) { return q.row === row && Math.abs(q.x - mx) < (q.w + tw) / 2 + 12; })) row++;
      placed.push({x: mx, w: tw, row: row});
      g.strokeStyle = m.color; g.setLineDash([3, 3]); g.beginPath(); g.moveTo(mx, padT); g.lineTo(mx, H - padB); g.stroke(); g.setLineDash([]);
      g.fillStyle = m.color; g.textAlign = "center"; g.fillText(m.label, mx, H - padB + 8 + row * 11);
    });
    g.fillStyle = "#2b8a3e"; g.textAlign = "left"; g.fillText("獲利區", padL + 2, padT - 6);
    g.fillStyle = "#e03131"; g.textAlign = "right"; g.fillText("虧損區", W - padR - 2, padT - 6);
  });
}

// ---------- 法人買賣超 ----------
function renderInst() {
  var box = h("section", {class: "instp"}), R = MARKET.ov && MARKET.ov.instRank;
  var on = subNav("inst", box, [["chip", "🎯 籌碼追蹤"], ["rank", "法人買賣超"]]);
  if (on("chip")) { chipBox(box); return box; }
  box.appendChild(h("h2", {class: "ptitle"}, "三大法人買賣超"));
  if (!R) { box.appendChild(h("p", {class: "note"}, "個股法人資料還沒抓到（執行 extra 後會出現）。")); return box; }
  var who = state.instWho || "f", names = {f: "外資", i: "投信", d: "自營商", t: "三大合計"};
  box.appendChild(h("div", {class: "seg2"}, ["f", "i", "d", "t"].map(function (k) {
    return h("button", {class: k === who ? "on" : "", onclick: function () { state.instWho = k; render(); }}, names[k]);
  })));
  box.appendChild(h("div", {class: "vts"}, vtag("資料 " + md(R.date)), vtag("單位：張"), vtag("金額用收盤價估")));
  var streak = {f: "fDays", i: "iDays"}[who];
  var table = function (title, rows, dir) {
    box.appendChild(h("h3", {}, (dir > 0 ? "🔴 " : "🟢 ") + names[who] + title + " 前 " + rows.length + " 名"));
    var vmx = Math.max.apply(null, [1].concat(rows.map(function (r) { return Math.abs(r[3] || 0); })));
    if (!rows.length) { box.appendChild(h("p", {class: "note"}, "沒有資料。")); return; }
    var t = h("table", {class: "irk"}, h("tr", {}, h("th", {}, "#"), h("th", {}, "股票"), h("th", {}, "張數"), h("th", {}, "金額(億)"), streak ? h("th", {}, "連續") : null));
    rows.forEach(function (r, n) {
      var s = BY_CODE[r[0]], days = s && streak ? s.p.e[streak] : null;
      t.appendChild(h("tr", {class: s ? "clk" : "", onclick: s ? function () { openDetail(r[0]); } : null},
        h("td", {class: "meta"}, n + 1),
        h("td", {}, h("b", {}, r[0]), " " + r[1], h("div", {class: "sfbar", style: "margin:5px 0 2px"}, h("i", {class: dir > 0 ? "in" : "out", style: "width:" + pc1(Math.abs(r[3] || 0) / vmx * 100)}))),
        h("td", {class: dir > 0 ? "up" : "down"}, (r[3] > 0 ? "+" : "") + fi(r[3])),
        h("td", {class: dir > 0 ? "up" : "down"}, r[4] == null ? "—" : (r[4] > 0 ? "+" : "") + r[4].toFixed(2)),
        streak ? h("td", {class: "meta"}, days ? (days > 0 ? "連買 " + days : "連賣 " + -days) + " 日" : "—") : null));
    });
    box.appendChild(t);
  };
  table("買超", R[who].buy, 1);
  table("賣超", R[who].sell, -1);
  box.appendChild(tip("說明", "外資不含外資自營商；自營商含自行買賣與避險。「連續」只算成交額較大的股票，天數依已累積的資料計算。點股票看 K 線。", "instnote"));
  return box;
}

// ---------- 籌碼追蹤（外資／投信當日買賣超變化） ----------
function chipBox(box) {
  var C = MARKET.ov && MARKET.ov.chip;
  if (!C) return;
  box.appendChild(h("h2", {class: "ptitle"}, "🎯 籌碼追蹤"));
  box.appendChild(h("div", {class: "vts"}, vtag("資料 " + md(C.date)), vtag("明顯變化 " + C.total + " 檔"), vtag("長條＝占當天成交量")));
  var N = C.names, S = C.stats || {}, B = S.base || {};
  var pct = function (x) { return x == null ? "—" : (x > 0 ? "+" : "") + x.toFixed(1) + "%"; };
  var who = state.chipKind && C.groups[state.chipKind] ? state.chipKind : Object.keys(C.groups)[0];
  if (!who) { box.appendChild(h("p", {class: "note"}, "今天沒有符合條件的個股。")); return; }
  box.appendChild(h("div", {class: "seg2", style: "flex-wrap:wrap"}, Object.keys(C.groups).map(function (k) {
    return h("button", {class: k === who ? "on" : "", onclick: function () { state.chipKind = k; render(); }}, N[k] + " " + C.groups[k].length);
  })));
  var st = S[who];
  if (st && B.d5 != null) {
    var ex = st.d5 != null ? st.d5 - B.d5 : null;
    box.appendChild(h("div", {class: "card flat vc"}, h("div", {class: "vts", style: "margin-top:0"}, h("b", {}, "過去這樣選的結果"), ex == null ? null : vtag((ex >= 0 ? "▲ 比全部股票好 " : "▼ 比全部股票差 ") + Math.abs(ex).toFixed(1) + " 點", ex >= 0 ? "up" : "down"), vtag("未扣成本", "warn")),
      winHead(), winRow("隔天", {n: st.n, win: st.w1, avg: st.d1}, 0, " 次"), winRow("5 天後", {n: st.n5 != null ? st.n5 : st.n, win: st.w5, avg: st.d5}, 0, " 次"), winRow("全部股票 5 天", {n: B.n5, win: B.w5, avg: B.d5}, 0, " 次"),
      h("div", {class: "tag"}, "近 " + C.days + " 個交易日")));
  }
  var cmx = Math.max.apply(null, [5].concat(C.groups[who].map(function (r) { return Math.max(Math.abs(r.fp || 0), Math.abs(r.tp || 0)); })));
  C.groups[who].forEach(function (r) {
    var s = BY_CODE[r.c], key = /(守|跌破|站上|留意|反彈到) ?([\d,.]*\d)/.exec(r.adv || ""), KW = {"守": "🛡 守 ", "跌破": "⚠️ 跌破 ", "站上": "🚀 站上 ", "留意": "🛡 守 ", "反彈到": "🧱 壓力 "};
    var who2 = function (lab, v, p, d) { var w = divRow(lab, p, cmx, sgp(p)); w.lastChild.appendChild(h("div", {class: "tag"}, (v > 0 ? "+" : "") + fi(v) + " 張" + (d ? "・連" + (d > 0 ? "買 " : "賣 ") + Math.abs(d) : ""))); return w; };
    box.appendChild(h("div", {class: "card vc", onclick: s ? function () { openDetail(r.c); } : null},
      h("div", {class: "vch"}, h("div", {}, h("span", {class: "nm"}, r.c + " " + r.n), " ", h("span", {class: "tag"}, r.sec || "")),
        h("div", {class: "pr"}, h("b", {class: cls(r.chg)}, r.close), " ", h("span", {class: "small " + cls(r.chg)}, pct(r.chg)))),
      h("div", {class: "dvs"}, who2("外資", r.f, r.fp, r.fDays), who2("投信", r.t, r.tp, r.tDays)),
      h("div", {class: "vts"}, vtag((r.amt > 0 ? "買 " : "賣 ") + Math.abs(r.amt).toFixed(1) + " 億", cls(r.amt)), key ? vtag(KW[key[1]] + key[2], "key") : null, key ? tip("追蹤重點", r.adv, "chip" + who + r.c) : null),
      key ? null : h("div", {class: "small"}, "👉 " + r.adv)));
  });
  var P = C.prev;
  if (P && P.rows.length) {
    box.appendChild(h("h3", {}, "昨天（" + P.date + "）名單今天表現" + (P.hit != null ? "：方向對 " + P.hit + "%" : "")));
    var t = h("table", {class: "irk"}, h("tr", {}, h("th", {}, "類別"), h("th", {}, "股票"), h("th", {}, "今天"), h("th", {}, "法人續")));
    P.rows.forEach(function (r) {
      var s = BY_CODE[r.c];
      t.appendChild(h("tr", {class: s ? "clk" : "", onclick: s ? function () { openDetail(r.c); } : null},
        h("td", {class: "meta"}, N[r.kind]), h("td", {}, h("b", {}, r.c), " " + r.n),
        h("td", {class: cls(r.chg)}, pct(r.chg)), h("td", {}, r.cont ? "✅" : "—")));
    });
    box.appendChild(t);
  }
  box.appendChild(tip("分類規則", "土洋同買＝外資、投信同買合計 ≥ 成交量 8%；投信轉買＝前 5 日沒買、今買 ≥ 3%；投信連買＝連 3 天以上、今買 ≥ 2%；外資轉買＝前 3 日都賣、今買 ≥ 8%；法人逆勢買＝合計買 ≥ 10% 但收跌 ≥ 1%；土洋同賣／投信轉賣為警示。只列近 5 日均成交值上市 1 億／上櫃 0.5 億以上、主角淨額 2000 萬以上。價位只是拿來追蹤，不是買賣指令。", "chiprule"));
  box.appendChild(h("p", {class: "note"}, "價位只供追蹤，不是買賣指令。"));
}

// ---------- 查詢個股 ----------
function lsGet(k) { try { var v = JSON.parse(localStorage.getItem(k) || "[]"); return Array.isArray(v) ? v : []; } catch (e) { return []; } }
function lsSet(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
function addRecent(code) { lsSet("dt_recent", [code].concat(lsGet("dt_recent").filter(function (c) { return c !== code; })).slice(0, 12)); }
function isWatched(code) { return lsGet("dt_watch").indexOf(code) >= 0; }
var WATCHLIST_API = "";   // 追蹤同步 Worker 部署後填 URL；空=未啟用，走同步指令 fallback
function syncWatchlist() {
  var el = document.getElementById("watch-sync-status");
  if (!WATCHLIST_API) { if (el) el.textContent = "（未同步伺服器）"; return; }
  var arr = lsGet("dt_watch").filter(function (c) { return BY_CODE[c]; }).map(function (c) { return {code: c, kind: "levels", name: BY_CODE[c].p.name}; });
  fetch(WATCHLIST_API + "/watchlist", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({alerts: arr})})
    .then(function (r) { if (!r.ok) throw 0; if (el) el.textContent = "（已同步）"; })
    .catch(function () { if (el) el.textContent = "（同步失敗）"; alertBanner("追蹤同步失敗，請按同步 DC 貼給大拇哥"); });
}
function toggleWatch(code) {
  var w = lsGet("dt_watch");
  lsSet("dt_watch", w.indexOf(code) >= 0 ? w.filter(function (c) { return c !== code; }) : w.concat([code]));
  syncWatchlist();
}
function levelsJS(s) {
  var p = s && s.p; if (!p || !p.c || p.c.length < 6) return [];
  var L = p.c.length - 1, hi = p.h[L], lo = p.l[L], cl = p.c[L], P = (hi + lo + cl) / 3, lv = [];
  var pl = plan(p, MARKET.price || {}, 5, MARKET.long);
  if (pl) { lv.push(["進場價", pl.entry, "up"], ["目標價", pl.target, "up"], ["停損價", pl.stop, "down"]); }
  lv.push(["R1 第一壓力", r2(2 * P - lo), "up"], ["R2 第二壓力", r2(P + hi - lo), "up"],
    ["S1 第一支撐", r2(2 * P - hi), "down"], ["S2 第二支撐", r2(P - (hi - lo)), "down"],
    ["P 樞紐（站上）", r2(P), "up"], ["P 樞紐（跌破）", r2(P), "down"]);
  return lv;
}
function alertBanner(msg) {
  var b = document.getElementById("alert-banner");
  if (!b) { b = h("div", {id: "alert-banner", style: "position:fixed;left:10px;right:10px;top:calc(env(safe-area-inset-top) + 8px);z-index:99;display:flex;flex-direction:column;gap:6px"}); document.body.appendChild(b); }
  var item = h("div", {style: "background:#1971c2;color:#fff;border-radius:12px;padding:10px 12px;font-size:14px;box-shadow:0 4px 14px rgba(0,0,0,.25)", onclick: function () { item.remove(); }}, msg);
  b.appendChild(item);
  setTimeout(function () { item.remove(); }, 2000);
  try { if (window.Notification && Notification.permission === "granted") new Notification("公杯會到價提醒", {body: msg}); } catch (e) {}
  try { if (navigator.vibrate) navigator.vibrate(200); } catch (e) {}
}
function checkAlerts(qs) {
  var today = new Date().toISOString().slice(0, 10), fired = {};
  try { fired = JSON.parse(localStorage.getItem("dt_alert_fired") || "{}"); } catch (e) {}
  if (fired.date !== today) fired = {date: today, keys: []};
  var changed = false;
  lsGet("dt_watch").forEach(function (code) {
    var q = qs[code], s = BY_CODE[code];
    if (!q || q.p == null || !s) return;
    if (barsBefore(s.p, LIVE.date) < s.p.dates.length) return;   // 盤後更新後算出來的是明天的價位，不能拿今天收盤價去比
    levelsJS(s).forEach(function (lv) {
      var key = code + "|" + lv[0];
      if (fired.keys.indexOf(key) >= 0) return;
      if ((lv[2] === "up" && q.p >= lv[1]) || (lv[2] === "down" && q.p <= lv[1])) {
        fired.keys.push(key); changed = true;
        alertBanner("🔔 " + code + " " + s.p.name + " 到價 " + lv[0].replace(/（.*）/, "") + " " + (lv[2] === "up" ? "突破" : "跌破") + " " + lv[1] + "，現價 " + q.p);
      }
    });
  });
  if (changed) { try { localStorage.setItem("dt_alert_fired", JSON.stringify(fired)); } catch (e) {} }
}

var NF_EVENTS = [["candidate_near","接近進場預警"],["candidate_entry","候選進場"],["candidate_stop","候選停損"],["candidate_target","候選目標"],["candidate_breakeven","保本"],["candidate_trailing","移動停利"],["rebound","反彈訊號"],["rb_support","跌深好股到支撐"],["rb_break","跌深好股跌破支撐"],["rb_resist","跌深好股突破壓力"],["short_candidate","做空候選"],["gap","竭盡缺口"],["pick_long","盤中選股多"],["pick_short","盤中選股空"],["flow","大單打入"],["streak","連買連賣"],["price_alert","到價提醒"],["overnight","隔日沖"],["big","大額成交"],["wall","掛單牆"],["sig","策略訊號"],["report","盤前盤後報告"],["system","監控啟動/異常"],["exit","出場提醒"]];
var NF_DEF = {events:{big:false,wall:false,pick_short:false,sig:false,flow:false,streak:false},fibZones:["low","mid","high"],volRatioMin:0,rrMin:0,biasZones:["bull","neutral","bear"],nearPct:0.5};

function applyZoom() {
  var z = "standard";
  try { z = localStorage.getItem("dt_zoom") || "standard"; } catch (e) {}
  if (["small", "standard", "large"].indexOf(z) < 0) z = "standard";
  document.documentElement.setAttribute("data-zoom", z);
  return z;
}
function zoomCtl() {
  var cur = applyZoom();
  var wrap = h("span", {class: "zoomctl"});
  [["small", "小"], ["standard", "標準"], ["large", "大"]].forEach(function (o) {
    wrap.appendChild(h("button", {class: cur === o[0] ? "on" : "", onclick: function () {
      try { localStorage.setItem("dt_zoom", o[0]); } catch (e) {}
      applyZoom(); render();
    }}, o[1]));
  });
  return wrap;
}
applyZoom();
function drawNotifyFilter(box) {
  var cur = null;
  try { cur = JSON.parse(localStorage.getItem("dt_notify_filter") || "null"); } catch (e) {}
  // 2026-12-31 停推大單打入、連買連賣：手機裡存的舊設定也跟著關一次，不然按「同步」會把推播打開；之後要再打開照勾
  if (cur && cur.events && !cur.v1231) { cur.events.flow = cur.events.streak = false; cur.v1231 = 1; lsSet("dt_notify_filter", cur); }
  if (!cur) { cur = JSON.parse(JSON.stringify(NF_DEF)); cur.v1231 = 1; NF_EVENTS.forEach(function (e) { if (cur.events[e[0]] === undefined) cur.events[e[0]] = true; }); }
  var wrap = h("div", {});
  wrap.appendChild(h("p", {class: "note"}, "不符合條件不推 DC（記錄照常）。改完按「同步通知篩選」貼給大拇哥寫入，盤中監控隔日生效。"));
  wrap.appendChild(h("button", {class: "chip btn", onclick: function () {
    // 核心模式預設（2026-12-24）：只推有證據策略，sig/大單打入/連買/選股空/big/wall 停推，rr 下限 1.2；監控異常一定要推（2026-12-31 補上，以前會一起關掉）
    var core = {candidate_near:1,candidate_entry:1,candidate_stop:1,candidate_target:1,candidate_breakeven:1,candidate_trailing:1,rebound:1,rb_support:1,rb_break:1,rb_resist:1,short_candidate:1,gap:1,pick_long:1,price_alert:1,overnight:1,report:1,system:1,exit:1};
    NF_EVENTS.forEach(function (e) { cur.events[e[0]] = !!core[e[0]]; });
    cur.rrMin = 1.2; lsSet("dt_notify_filter", cur); render();
    alertBanner("已套用核心模式預設，按「同步通知篩選」貼給大拇哥生效");
  }}, "🎯 核心模式預設（一鍵）"));
  NF_EVENTS.forEach(function (e) {
    var cb = h("input", {type: "checkbox"}); cb.checked = cur.events[e[0]] !== false;
    cb.onchange = function () { cur.events[e[0]] = cb.checked; lsSet("dt_notify_filter", cur); };
    wrap.appendChild(h("label", {style: "display:inline-block;margin:4px 10px 4px 0"}, cb, " " + e[1]));
  });
  function multi(title, key, opts) {
    wrap.appendChild(h("p", {class: "note"}, title));
    opts.forEach(function (o) {
      var cb = h("input", {type: "checkbox"}); cb.checked = cur[key].indexOf(o[0]) >= 0;
      cb.onchange = function () { cur[key] = cb.checked ? cur[key].concat(o[0]) : cur[key].filter(function (x) { return x !== o[0]; }); lsSet("dt_notify_filter", cur); };
      wrap.appendChild(h("label", {style: "display:inline-block;margin:4px 10px 4px 0"}, cb, " " + o[1]));
    });
  }
  multi("斐波位置（候選）", "fibZones", [["low","低檔"],["mid","中段"],["high","高檔"]]);
  multi("大盤偏向（候選推播）", "biasZones", [["bull","偏多"],["neutral","中性"],["bear","偏空"]]);
  [["volRatioMin","量比下限（0=不限）"],["rrMin","風報比下限（0=不限）"],["nearPct","接近進場預警距離 %（預設 0.5）"]].forEach(function (f) {
    var inp = h("input", {type: "number", step: "0.1", min: "0", value: cur[f[0]] || 0, style: "width:80px"});
    inp.onchange = function () { cur[f[0]] = parseFloat(inp.value) || 0; lsSet("dt_notify_filter", cur); };
    wrap.appendChild(h("label", {style: "display:block;margin:6px 0"}, f[1] + " ", inp));
  });
  wrap.appendChild(h("button", {class: "lnk", onclick: function () {
    var txt = "同步通知篩選：" + JSON.stringify(cur);
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(txt).then(function () { alertBanner("已複製同步指令，貼給大拇哥即可套用 DC 篩選"); }, function () { alertBanner(txt); });
    else alertBanner(txt);
  }}, "同步通知篩選"));
  box.appendChild(wrap);
}

function syncAlertsDC() {
  var arr = lsGet("dt_watch").filter(function (c) { return BY_CODE[c]; }).map(function (c) { return {code: c, kind: "levels", name: BY_CODE[c].p.name}; });
  var txt = "同步到價提醒：" + JSON.stringify({alerts: arr});
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(txt).then(function () { alertBanner("已複製同步指令，貼到 Muse 對話給大拇哥即可同步 DC 通知"); }, function () { alertBanner(txt); });
  else alertBanner(txt);
}


var LEADERS = null;
function leaderBadge(code) {
  if (!LEADERS) {
    LEADERS = {};
    var best = {};
    STOCKS.forEach(function (s) {
      var cap = s.p.e && s.p.e.cap;
      if (s.p.sec && cap && (!best[s.p.sec] || cap > best[s.p.sec][1])) best[s.p.sec] = [s.p.code, cap];
    });
    Object.keys(best).forEach(function (sec) { LEADERS[best[sec][0]] = sec; });
  }
  return LEADERS[code] ? h("span", {class: "badge leader"}, "👑 產業龍頭") : null;
}
function stockRow(s, extra) {
  var m = s.m, p = s.p, pk = PICK_BY_CODE[p.code] || SHORT_BY_CODE[p.code];
  return h("div", {class: "srow", onclick: function () { openDetail(p.code); }},
    h("div", {class: "sl"}, h("div", {}, h("b", {}, p.code), " " + p.name, leaderBadge(p.code), pk ? h("span", {class: "badge pick"}, PICK_BY_CODE[p.code] ? "候選" : "空方候選") : null, dispBadge(m)),
      h("div", {class: "tag"}, (p.sec || "") + "　" + mktName(p.mkt) + (extra ? "　" + extra : ""))),
    h("div", {class: "sr"}, (function () {
      var q = listQuote(p.code), px = q ? +Number(q.p).toFixed(2) : f2(m.close), cg = q ? q.chg : m.chg;
      return [h("b", {class: cls(cg), "data-lp": p.code}, px), h("div", {class: cls(cg) + " small", "data-lc": p.code}, q ? ((cg > 0 ? "+" : "") + cg + "%") : fp(cg))];
    })()));
}
function searchHits(t) {
  t = t.trim().toLowerCase();
  if (!t) return [];
  var hits = STOCKS.filter(function (s) { return s.p.code.indexOf(t) === 0 || s.p.name.toLowerCase().indexOf(t) >= 0; });
  hits.sort(function (a, b) {
    var ra = a.p.code === t ? 0 : a.p.code.indexOf(t) === 0 ? 1 : a.p.name.toLowerCase().indexOf(t) === 0 ? 2 : 3;
    var rb = b.p.code === t ? 0 : b.p.code.indexOf(t) === 0 ? 1 : b.p.name.toLowerCase().indexOf(t) === 0 ? 2 : 3;
    return ra - rb || (b.m.turnover || 0) - (a.m.turnover || 0);
  });
  return hits.slice(0, 30);
}
function planLines(x) {   // 三段計畫的完整文字（收在「數字與細節」）
  if (!x.plans || !x.plans.length) return null;
  var ic = {"可進": "🟢", "觀察": "🟡", "失效": "🔴"};
  var rows = x.plans.map(function (p) {
    return h("p", {}, h("b", {}, (ic[p.state] || "") + " " + p.label + " " + p.state), "・進 " + f2(tk(p.entryLow)) + "–" + f2(tk(p.entryHigh)) + "・停損 " + f2(tk(p.stop)) +
      "・目標 " + f2(tk(p.target1)) + "/" + f2(tk(p.target2)) + (p.rr != null ? "・rr " + p.rr : "") +
      (p.batches ? "・分批 " + p.batches.map(function (v) { return f2(tk(v)); }).join("/") : "") +
      "・移停 " + p.trail + "・" + p.timeStop +
      (p.invalid && p.invalid.length ? "（" + p.invalid.join("；") + "）" : ""));
  });
  if (x.instpv && !x.instpv.missing) { var d = x.instpv, sg = function (v, u) { return v == null ? "—" : (v > 0 ? "+" : "") + v + (u || ""); };
    rows.push(h("p", {}, "🧭 方向 " + d.kind + " " + sg(d.score) + "（影子不計分）・外資20日 " + sg(d.f20, "張") + "（" + sg(d.fPct20, "%") + "）・投信20日 " + sg(d.t20, "張") + "（" + sg(d.tPct20, "%") + "）" +
      (d.chg20 != null ? "・20日價 " + sg(d.chg20, "%") : "") + (x.ema ? "・EMA " + x.ema.ema12_26.state + (x.ema.signal ? "・🟢上穿" : "") : ""))); }
  else if (x.ema) { var e = x.ema, cr = function (c, lab) { return lab + c.state + (c.crossDaysAgo != null && c.crossDaysAgo <= 20 ? "（" + c.crossDaysAgo + "日前交叉）" : ""); };
    rows.push(h("p", {}, "📈 EMA影子 " + cr(e.ema12_26, "12/26 ") + "・" + cr(e.ema50_200, "50/200 ") +
      (e.volConfirm ? "・量能確認" : "・量能未確認") + (e.signal ? "・🟢上穿訊號" : ""))); }
  return rows;
}
function planScales(x) {   // 短中長三段各一條價位尺
  var ic = {"可進": "🟢", "觀察": "🟡", "失效": "🔴"};
  return (x.plans || []).map(function (p) {
    var sc = priceScale({now: x.close, stop: tk(p.stop), lo: tk(p.entryLow), hi: tk(p.entryHigh), label: p.label, marks: [{px: tk(p.target1), c: "up", t: "目標 1"}, {px: tk(p.target2), c: "up", t: "目標 2"}]});
    sc.className += " sm";
    return h("div", {class: "hz"}, h("div", {class: "s"}, (ic[p.state] || "⚪") + " " + p.label.split(" ")[0], h("div", {class: "tag"}, p.state)), sc,
      h("div", {class: "r"}, h("b", {}, p.rr == null ? "—" : p.rr), h("div", {class: "tag"}, "風報")));
  });
}
function swingCard(x, key, pass) {   // 波段推薦一檔（2026-12-31 改版：原本整排文字在手機上會擠出畫面）
  var k = function (v, u) { return v == null ? "資料不足" : (v > 0 ? "+" : "") + v + (u || ""); }, n0 = function (v) { return v == null ? null : Math.round(v); };
  var few = function (lab, v, txt, c) { return v == null ? vtag(lab + " 資料不足", "nd") : vtag(lab + " " + txt, c); };
  return h("div", {class: "card vc", onclick: function () { if (BY_CODE[x.code]) openDetail(x.code); }},
    h("div", {class: "vch"}, h("div", {}, h("span", {class: "nm"}, x.code + " " + x.name), " ", x.leader ? h("span", {class: "badge leader"}, "👑 龍頭") : null, x.mgWarn ? h("span", {class: "badge"}, "⚠️ 融資未退") : null,
        pass == null ? null : h("span", {class: "badge" + (pass ? " ok" : "")}, pass ? "✅ 通過篩選" : "未通過篩選")),
      h("div", {class: "pr"}, h("b", {}, x.close == null ? "—" : f2(x.close)), h("div", {class: "small tag"}, "收盤"))),
    planScales(x),
    h("div", {class: "vts"}, x.fpe != null ? vtag("本益比 " + x.pe + " → " + x.fpe, "", "今年 → 明年（推估）") : few("本益比", x.pe, String(x.pe)),
      x.g != null ? vtag("營收 " + k(n0(x.g), "%"), cls(x.g)) : null, x.mom != null ? vtag("EPS 動能 " + k(n0(x.mom), "%"), cls(x.mom)) : null,
      few("離高點", x.dd, n0(x.dd) + "%", cls(x.dd)), few("季線", x.ma60, k(x.ma60, "%"), cls(x.ma60)),
      x.rsi == null ? null : vtag("RSI " + x.rsi + (x.rsi < 30 ? " 超賣" : x.rsi > 70 ? " 過熱" : ""), x.rsi < 30 || x.rsi > 70 ? "warn" : ""),
      tip("數字與細節", [planLines(x),
      h("p", {}, "📐 月線 " + k(x.ma20, "%") + "・季線 " + k(x.ma60, "%") + (x.volr == null ? "" : "・量比 " + x.volr) + (x.mgChg == null ? "" : "・融資 " + k(x.mgChg, "張")) + (x.bigChg == null ? "" : "・大戶 " + k(x.bigChg, "%")) +
        (x.revMoM == null ? "" : "・營收月增 " + k(n0(x.revMoM), "%") + (x.accel > 5 ? "（加速）" : ""))),
      h("p", {}, "🏰 " + [x.leader ? "產業龍頭" : "", x.roe == null ? "" : "ROE（今年累計）" + x.roe + "%", x.dy == null ? "" : "殖利率 " + x.dy + "%", x.pb == null ? "" : "股價淨值比 " + x.pb, x.ig == null ? "" : "隱含成長 " + x.ig + "%/年"].filter(Boolean).join("・"))], "sw" + key + x.code)));
}
function swingBox() {
  var S = MARKET.swing;
  if (!S || !S.groups || !S.groups.length) return null;
  var box = h("div", {});
  box.appendChild(h("div", {class: "vts"}, vtag("資料 " + md(S.date)), vtag("通過 " + S.n + " 檔"), vtag("⚠️ 還沒回測，不是買賣建議", "warn")));
  box.appendChild(h("p", {class: "warn"}, "⚠️ 2027 情境：AI 波段部位嚴設停損、不追高本益比"));
  box.appendChild(tip("圖怎麼看", h("div", {}, h("p", {}, "每檔三條線是短、中、長三段計畫：虛線塊＝停損、藍色＝進場區、紅線＝目標，黑色箭頭＝收盤價。🟢 可進、🟡 觀察、🔴 失效；可進要風報 1.8 以上而且融資已退。為什麼還在觀察，寫在「數字與細節」每一段的括號裡。"),
    h("p", {}, "停損、分批停利、移動停利、時間停損先寫好，進場靠選股、出場靠紀律。可進的計畫會追蹤 20/60/120 日，目前只顯示、不計分。")), "swhow"));
  box.appendChild(tip("怎麼選的、2027 情境", h("div", {}, h("p", {}, "從近半年高點回檔 10% 以上、目前本益比不在景氣高峰，再依明年本益比、營收成長和 EPS 動能排名。明年本益比是推估。隱含成長＝葛拉漢倒推（Y=台灣10年公債1.93%，利率低故普遍偏低，看相對不看絕對，先顯示不計分）。"),
    h("p", {}, "資本支出調降、AI 零組件砍單、算力供給過剩時，相對受惠看 AI 應用、邊緣運算等非資本支出族群。")), "swwhy"));
  var table = function (gs, key) {
    return h("div", {}, gs.map(function (g) { return [h("div", {class: "vts", style: "margin-top:12px"}, h("b", {}, g.sec), vtag("通過 " + g.n + " 檔")), g.items.map(function (x) { return swingCard(x, key + g.sec); })]; }));
  };
  if (S.ai && S.ai.items && S.ai.items.length)
    box.appendChild(table([{sec: "🤖 AI 概念股前 " + S.ai.items.length, n: S.ai.n, items: S.ai.items}], "ai"));
  if (S.ai && S.ai.cats && S.ai.cats.length) {
    box.appendChild(h("details", {class: "grp"}, h("summary", {}, h("span", {class: "gname"}, "🗺️ AI 產業鏈分類（每類前 2）")),
      h("div", {style: "padding:0 8px 6px"}, table(S.ai.cats.filter(function (c) { return c.items.length; })
        .map(function (c) { return {sec: c.cat, n: c.n, items: c.items}; }), "cat"))));
  }
  if (S.themes && S.themes.length) box.appendChild(h("details", {class: "grp"}, h("summary", {}, h("span", {class: "gname"}, "🎯 2027 三主題追蹤"), h("span", {class: "gsub"}, "資安・太空・ASIC，先觀察不計分")),
    h("div", {style: "padding:0 8px 6px"}, S.themes.map(function (t) { return [h("div", {class: "vts", style: "margin-top:12px"}, h("b", {}, t.cat)), t.items.map(function (x) { return swingCard(x, "th" + t.cat, !!x.pass); })]; }))));
  if (S.perf && S.perf.days) {
    var pf = S.perf, d20 = (pf.dir || {}).d20 || {}, body = h("div", {}, winHead("AI 前 5 入選後"), [["5 日", pf.d5], ["10 日", pf.d10], ["20 日", pf.d20]].map(function (r) { return winRow(r[0], r[1], 20); }));
    if (pf.plans) { body.appendChild(winHead("可進計畫")); [["20 日", pf.plans.d20], ["60 日", pf.plans.d60], ["120 日", pf.plans.d120]].forEach(function (r) { body.appendChild(winRow(r[0], r[1], 30)); }); }
    if (pf.dir) { body.appendChild(winHead("法人方向（20 日）")); ["支撐", "中性", "出貨", "逆勢接"].forEach(function (z) { body.appendChild(winRow(z, d20[z], 30)); }); }
    body.appendChild(tip("說明", "可進計畫和法人方向含成本、事件去重、不計分；滿 60 日且事件 30 筆以上才評估升級。法人方向已記錄 " + (pf.dirEvents || 0) + " 事件。", "swperf"));
    box.appendChild(foldBox("績效", "入選後表現", "已記錄 " + pf.days + " 天", false, body));
  }
  if (S.orders && (S.orders.ict || S.orders.elec)) {
    var od = function (lab, o) { return o ? h("div", {}, h("b", {}, lab + " " + Math.round(o.usd_m / 100) / 10 + " 億美元"), h("div", {class: "dvs"}, divRow("年增", o.yoy, 100, sgp(o.yoy)), divRow("月增", o.mom, 100, sgp(o.mom)))) : null; };
    box.appendChild(foldBox("訂單", "📦 外銷訂單", (S.orders.ict || S.orders.elec).ym + "・經濟部", false, h("div", {}, od("資通產品", S.orders.ict), od("電子產品", S.orders.elec),
      tip("怎麼看", "接單領先出貨 1～2 個月，年增轉弱＝AI 訂單需求降溫訊號。", "sword"))));
  }
  if (S.cmp && S.cmp.ai && S.cmp.oth) {
    var A = S.cmp.ai, O = S.cmp.oth, vs = function (lab, a, b, u) { var mx = Math.max(Math.abs(a), Math.abs(b)) || 1, r = function (n, v) { return h("div", {class: "hb", style: "cursor:default;padding:2px 0"}, h("span", {class: "tag"}, n), h("span", {class: "tr"}, h("i", {style: "width:" + pc1(Math.abs(v) / mx * 100)})), h("b", {}, v + (u || ""))); };
      return h("div", {style: "margin:8px 0"}, h("b", {class: "small"}, lab), r("AI", a), r("其他", b)); };
    box.appendChild(foldBox("比較", "🤖 AI 和其他產業", "通過名單的中位數", false, h("div", {}, vs("通過檔數", A.n, O.n), vs("分數", A.score, O.score), vs("明年本益比", A.fpe, O.fpe), vs("營收成長", A.g, O.g, "%"), vs("營收月增", A.revMoM, O.revMoM, "%"), vs("離高點", A.dd, O.dd, "%"))));
  }
  box.appendChild(table(S.groups.slice(0, 4), "g"));
  if (S.groups.length > 4) box.appendChild(h("details", {class: "grp"}, h("summary", {}, h("span", {class: "gname"}, "其他 " + (S.groups.length - 4) + " 個產業")), h("div", {style: "padding:0 8px 6px"}, table(S.groups.slice(4), "g"))));
  var R = S.rules || {}, A2 = S.asof || {}, li = function (x) { return h("li", {}, x); };
  box.appendChild(h("details", {class: "grp"}, h("summary", {}, h("span", {class: "gname"}, "📐 篩選規則與說明")),
    h("div", {style: "padding:4px 12px 10px"}, h("ul", {class: "small"}, [
      li("今年 EPS ≈ 前三季累計 EPS × 4/3（EPS 資料 " + (A2.eps || "—") + "）"),
      li("明年 EPS ≈ 今年 EPS ×（1 + 成長率）；成長率＝單月與累計營收年增的平均（營收 " + (A2.revenue || "—") + "），計算時上限 40%"),
      li("條件：近20日均成交上市 ≥ 1 億／上櫃 ≥ 0.5 億、營收成長 ≥ " + R.min_g + "%、單月營收年增 ≥ 0、明年本益比 " + (R.fpe || [5, 20]).join("～") + " 倍、PEG ≤ " + R.max_peg),
      li("EPS 動能＝今年年化 EPS ÷ 近四季 EPS − 1，需 ≥ " + R.min_mom + "%；回檔＝距近半年高點，需 ≤ " + R.max_dd + "%"),
      li("目前本益比 < " + R.min_pe + " 倍的排除：多半是景氣循環高峰（如記憶體），獲利難再成長"),
      li("排序：明年本益比低 35%、營收成長 25%、EPS 動能 25%、營收品質 15%（單月年增高於累計＝近月加速＋月增率）；每產業取前 2 檔，AI 概念股另取前 5"),
      li("⚠️ 明年 EPS 是用營收成長推估，不是法人共識；毛利率變化、業外與一次性損益都沒算進去，也還沒回測。只當研究起點，進場仍要看技術面與停損")]))));
  return box;
}

// ---------- 盤中篩選（即時報價 + 訊號事件） ----------
var intraPreset = "strong";
function intraCustom() {
  var c = {};
  try { c = JSON.parse(localStorage.getItem("dt_intra_custom") || "{}"); } catch (e) {}
  return {dir: c.dir || "long", chg: c.chg != null ? c.chg : 2, vr: c.vr || 0, amt: c.amt || 0, brk: !!c.brk};
}

function intraBox() {
  var box = h("div", {});
  var qs = LIVE && LIVE.quotes;
  if (!qs || !Object.keys(qs).length) {
    box.appendChild(h("p", {class: "note"}, "盤中篩選在開盤後有即時報價時可用（約每 1 分鐘更新）。"));
    return box;
  }
  if (!STOCKS.length) { box.appendChild(h("p", {class: "nd0"}, "股票清單載入中…")); return box; }   // 以前這時會寫「0 檔、沒有符合的股票」
  var ev = {};
  (LIVE.events || []).forEach(function (e) { if (e.code) (ev[e.code] = ev[e.code] || []).push(e); });
  var rows = STOCKS.map(function (s) {
    var q = qs[s.p.code]; if (!q || q.p == null) return null;
    var n = barsBefore(s.p, LIVE.date), v5 = s.p.v.slice(0, n).filter(function (x) { return x; }).slice(-5);
    var avgV = v5.length ? v5.reduce(function (a, b) { return a + b; }, 0) / v5.length : null;
    var yHigh = n ? s.p.h[n - 1] : null;
    return {s: s, q: q, yh: yHigh, vr: avgV ? q.v / avgV : null, amt: q.p * q.v * 1000 / 1e8,
            brk: yHigh ? q.p > yHigh : false, evs: ev[s.p.code] || []};
  }).filter(Boolean);
  var presets = [
    ["strong", "🚀 強勢突破", function (r) { return r.q.chg >= 3 && r.brk; }, function (a, b) { return b.q.chg - a.q.chg; }],
    ["vol", "📊 量增價漲", function (r) { return r.q.chg > 0 && r.vr >= 1.5; }, function (a, b) { return b.vr - a.vr; }],
    ["streak", "🔥 大單連買", function (r) { return r.evs.some(function (e) { return e.type === "streak" && e.side === "long"; }); }, function (a, b) { return b.q.chg - a.q.chg; }],
    ["sell", "🧊 大單連賣", function (r) { return r.evs.some(function (e) { return e.type === "streak" && e.side === "short"; }); }, function (a, b) { return a.q.chg - b.q.chg; }],
    ["amt", "💰 成交金額", function (r) { return r.amt > 0; }, function (a, b) { return b.amt - a.amt; }],
    ["rebound", "↩️ 低點彈起", function (r) { return r.q.l && r.q.p >= r.q.l * 1.03 && r.q.chg < 3; }, function (a, b) { return (b.q.p / b.q.l) - (a.q.p / a.q.l); }],
    ["up", "🔺 漲幅排行", function (r) { return r.q.chg > 0; }, function (a, b) { return b.q.chg - a.q.chg; }],
    ["down", "🔻 跌幅排行", function (r) { return r.q.chg < 0; }, function (a, b) { return a.q.chg - b.q.chg; }],
    ["custom", "⚙️ 自訂", function (r) {
      var c = intraCustom();
      if (c.dir === "long" ? r.q.chg < c.chg : r.q.chg > -c.chg) return false;
      if (c.vr && (r.vr == null || r.vr < c.vr)) return false;
      if (c.amt && r.amt < c.amt) return false;
      if (c.brk && !r.brk) return false;
      return true;
    }, function (a, b) { return Math.abs(b.q.chg) - Math.abs(a.q.chg); }]
  ];
  box.appendChild(h("div", {class: "chips"}, presets.map(function (pr) {
    return h("button", {class: "chip btn" + (intraPreset === pr[0] ? " on" : ""), onclick: function () { intraPreset = pr[0]; render(); }}, pr[1]);
  })));

  if (intraPreset === "custom") {
    var c = intraCustom();
    var sel = function (key, label, opts) {
      return h("label", {class: "tag", style: "display:inline-flex;align-items:center;gap:4px;margin:2px 8px 2px 0"}, label,
        h("select", {onchange: function (e) { c[key] = key === "dir" ? e.target.value : +e.target.value; lsSet("dt_intra_custom", c); render(); }},
          opts.map(function (o) { return h("option", {value: o[0], selected: String(c[key]) === String(o[0]) ? "selected" : null}, o[1]); })));
    };
    box.appendChild(h("div", {class: "card flat", style: "padding:10px 12px;margin:8px 0"},
      sel("dir", "方向", [["long", "做多"], ["short", "做空"]]),
      sel("chg", "漲跌幅≥", [[0, "0%"], [1, "1%"], [2, "2%"], [3, "3%"], [5, "5%"], [7, "7%"]]),
      sel("vr", "量比≥", [[0, "不限"], [1, "1.0"], [1.5, "1.5"], [2, "2.0"], [3, "3.0"]]),
      sel("amt", "成交≥", [[0, "不限"], [1, "1億"], [3, "3億"], [5, "5億"], [10, "10億"]]),
      h("label", {class: "tag", style: "display:inline-flex;align-items:center;gap:4px"}, "突破昨高",
        h("input", {type: "checkbox", checked: c.brk ? "checked" : null, onchange: function (e) { c.brk = e.target.checked; lsSet("dt_intra_custom", c); render(); }}))));
  }
  var cur = presets.filter(function (pr) { return pr[0] === intraPreset; })[0] || presets[0];
  var hit = rows.filter(cur[2]).sort(cur[3]).slice(0, 30);
  box.appendChild(h("p", {class: "note"}, cur[1] + " " + rows.filter(cur[2]).length + " 檔" + (rows.filter(cur[2]).length > hit.length ? "（列前 " + hit.length + "）" : "") + "・約 1 分鐘更新"));
  if (hit.length) box.appendChild(tip("圖怎麼看", "橫條是今天最低到最高，黑色是現在，藍點線是均價，橘線是昨高（在今天高低之間才畫）。"));
  if (!hit.length) box.appendChild(h("p", {class: "nd0"}, "目前沒有符合的股票"));
  hit.forEach(function (r) {
    var row = stockRow(r.s, ""), yh = r.yh;
    row.querySelector(".sl").style.flex = "1";
    row.querySelector(".sl").appendChild(h("div", {class: "vts"}, r.brk ? vtag("🚀 過昨高", "up") : null, r.vr != null ? vtag("量 " + r.vr.toFixed(1) + " 倍", r.vr >= 2 ? "key" : "") : null, vtag(f1yi(r.amt))));
    var dr = dayRange(r.q, yh); if (dr) row.querySelector(".sl").appendChild(dr);
    box.appendChild(row);
  });
  return box;
}
function renderSearch() {
  var box = h("section", {class: "search-page"});
  var results = h("div", {});
  var draw = function () {
    results.innerHTML = "";
    var t = state.q || "";
    if (t.trim()) {
      var hits = searchHits(t);
      results.appendChild(h("h3", {}, "搜尋建議"));
      if (!hits.length) results.appendChild(h("p", {class: "note"}, "找不到符合的個股。這裡只收錄近5日均成交額上市≥" + (MARKET.universe_min_turnover / 1e8) + "億／上櫃≥" + ((MARKET.universe_min_turnover_tpex || MARKET.universe_min_turnover / 2) / 1e8) + "億、今日候選與處置／注意相關的股票。"));
      hits.forEach(function (s) { results.appendChild(stockRow(s)); });
      return;
    }
    var on = subNav("search", results, [["my", "我的追蹤"], ["swing", "📈 波段推薦"]]);
    if (on("swing")) { results.appendChild(swingBox() || h("p", {class: "note"}, "波段推薦還沒產生（盤後重建網頁後出現）。")); return; }
    var w = lsGet("dt_watch").filter(function (c) { return BY_CODE[c]; });
    results.appendChild(h("div", {class: "sh"}, h("h3", {}, "你的追蹤", h("span", {id: "watch-sync-status", class: "tag"}, WATCHLIST_API ? "" : "（未同步伺服器）")), w.length ? h("button", {class: "lnk", onclick: syncAlertsDC}, "同步 DC") : null));
    if (!w.length) results.appendChild(h("p", {class: "note"}, "在個股頁按「☆ 追蹤」加入；追蹤中的股票會依關鍵價位到價通知，取消追蹤即停止。"));
    w.forEach(function (c) { results.appendChild(stockRow(BY_CODE[c])); });
    var nfb = h("div", {}); drawNotifyFilter(nfb);
    results.appendChild(foldBox("設定", "通知篩選條件", "哪些提醒要推到 Discord", false, nfb));
    var rec = lsGet("dt_recent").filter(function (c) { return BY_CODE[c]; });
    results.appendChild(h("div", {class: "sh"}, h("h3", {}, "最近查詢"), rec.length ? h("button", {class: "lnk", onclick: function () { lsSet("dt_recent", []); draw(); }}, "清除") : null));
    if (!rec.length) results.appendChild(h("p", {class: "note"}, "還沒有查詢紀錄"));
    else results.appendChild(h("div", {class: "chips"}, rec.map(function (c) {
      return h("button", {class: "chip btn", onclick: function () { openDetail(c); }}, c + " " + BY_CODE[c].p.name); })));
  };
  var input = h("input", {id: "q", class: "search big", type: "search", inputmode: "search", autocomplete: "off",
    placeholder: "代碼或公司名稱（如 2330 或 台積電）", value: state.q || "",
    oninput: function (e) { state.q = e.target.value; draw(); },
    onkeydown: function (e) { if (e.key === "Enter") { var hits = searchHits(state.q || ""); if (hits.length) openDetail(hits[0].p.code); } }});
  box.appendChild(input);
  box.appendChild(results);
  draw();
  return box;
}

// ---------- 今日候選 ----------
function f1yi(v) { return v == null ? "—" : (v >= 100 ? Math.round(v).toLocaleString() : v > 0 && v < 0.05 ? "不到 0.1" : (+v).toFixed(1)) + " 億"; }
function rulesBox() {
  var C = MARKET.criteria || {};
  var li = function (t) { return h("li", {}, t); };
  return h("details", {class: "grp"}, h("summary", {}, h("span", {class: "gname"}, h("span", {class: "foldtag"}, "規則"),
    "選股規則與盤中策略"), h("span", {class: "gsub"}, "原則・價位・盤中提醒")),
    h("div", {style: "padding:4px 12px 10px"},
      h("p", {class: "note"}, "原則：不過度回測，依技術指標、量價關係與投信/外資動向紀律下單；績效以模擬帳戶實際結果為準。"),
      h("h4", {}, "做多候選（技術指標＋量價篩選）"),
      h("ul", {class: "small"}, [
        li("流動性：昨日成交金額上市 ≥ " + fmt1((C.turnover_min || 2e8) / 1e8) + " 億／上櫃 ≥ " + fmt1((C.turnover_min_tpex || (C.turnover_min || 2e8) / 2) / 1e8) + " 億；單筆金額建議 ≤ 近5日均成交值的 1%～2%（卡片上的「單筆上限」）"),
        li("波動度：近5日平均振幅 ≥ " + (C.amp5_min || 3) + "%（蓋過手續費＋當沖證交稅，單趟約 0.3%～0.4%）"),
        li("量能：昨日量 ≥ 前5日均量 " + (C.vol_ratio_min || 2) + " 倍，收漲 ≥ 2% 且收在當日高檔"),
        li("排序加分：同族群多檔一起發動、月營收年增 ≥ 20%（外資／投信動向標示參考）"),
        li("排除：處置／注意股、不可現股當沖、昨日跌停、進場價離隔天漲停不到 2%"),
        li("價位：進場＝昨高上方一檔；停損＝進場 − 0.7 × 前5日平均振幅（停損距離逾 3.5% 的候選剔除）；目標＝進場 + 0.7 × 前5日平均振幅（不超過漲停）"),
        li("開盤濾網：開盤價在昨收的平盤～+3% 之間、而且還沒到進場價才做；開低（弱）不做，開盤就已越過進場價算跳空不追。昨天收在最高（例如漲停）的候選，等於只剩平盤開出才做。盤中監控 09:00 會通知「今天不做」或「跳空不追」"),
        li("昨日漲停的會標「昨日漲停」：隔天常跳空，開高不追"),
        li("紀律：訊號觸發才進場、停損照計畫執行，不情緒下單；調整依實際績效與指標訊號，不過度回測")]),
      h("h4", {}, "盤中策略提醒（Discord，只對做多候選）"),
      h("ul", {class: "small"}, [
        li("09:05 前不發策略訊號，避開開盤前幾分鐘的情緒追價"),
        li("🔊 開盤量能：開盤 15 分鐘成交值達近5日均量 20% 以上"),
        li("🟢 ORB：突破開盤 5 分鐘高點，且當下量能是開盤以來平均的 1.5 倍以上"),
        li("📐 均價線：站上當日均價線後回測不破、再轉強（09:10 起）"),
        li("⚡ N字：盤中最高漲 2% 以上 → 回檔 1% 以上但守住均價線 → 放量突破前高（09:10 起）"),
        li("接近漲停（漲停價 2% 內）的訊號會加註「不追」")]),
      h("p", {class: "note"}, "均價線是用約 15 秒一次的即時行情估算，和看盤軟體的數字會有一點差。")));
}
// 跌深好股（2026-12-29；2026-12-31 改用價位尺）：業績好、跌過頭的股票，搭配斐波列出參考進場、停損、不追價、出場
function reboundCard(r) {
  var e = r.plan, o = r.orders, sg = function (v) { return (v > 0 ? "+" : "") + v + "%"; }, q = quoteOf(r.code);
  var ST = {zone: ["ok", "🎯 在進場區"], near: ["ok", "接近進場區"], pullback: ["", "⏳ 等拉回"], watch: ["warn", "👀 等轉強"], wait: ["", "✋ 先觀察"]}[r.state] || ["", r.state];
  if (r.state === "zone" && r.close < e.buyLow) ST = ["warn", "⬇️ 低於進場區"];
  var same = function (a) { return a && a.length ? "・近" + a.join("、") : ""; };
  var x1 = e.exits[0];
  return h("div", {class: "card vc", onclick: function () { openDetail(r.code); }},
    h("div", {class: "vch"}, h("div", {}, h("span", {class: "nm"}, r.code + " " + r.name), " ", h("span", {class: "badge " + ST[0]}, ST[1]), r.new ? h("span", {class: "badge pick"}, "新") : null),
      h("div", {class: "pr"}, h("b", {"data-lp": r.code, class: q ? cls(q.chg) : ""}, q ? +Number(q.p).toFixed(2) : r.close), h("div", {class: "small " + (q ? cls(q.chg) : "tag"), "data-lc": r.code}, q ? sgp(q.chg, 2) : "收盤"))),
    priceScale({code: r.code, now: q ? +Number(q.p).toFixed(2) : r.close, nowLab: q ? "現價" : "收", stop: e.stop, lo: e.buyLow, hi: e.buyHigh, label: r.name,
      marks: [r.state === "watch" ? {px: e.trigger, c: "ch", t: "轉強價"} : null].filter(Boolean).concat(e.exits.map(function (z, i) { return {px: z.px, c: "up", t: "出場 " + (i + 1)}; }))}),
    pxCells([["🛑 停損", String(e.stop), sg(e.loss), "down"], ["🎯 進場", e.buyLow + "～" + e.buyHigh, e.chase + " 以上不追", "en"],
      r.state === "watch" ? ["🔓 要先站上", String(e.trigger), "收盤價"] : null, x1 ? ["🏁 出場 1", String(x1.px), sg(x1.up), "up"] : null].filter(Boolean)),
    h("div", {class: "vts"}, vtag("📉 高點 " + r.drop + "%", "down"), vtag("營收 " + sg(r.yoy), r.yoy > 0 ? "up" : "", "單月營收年增"), vtag("本益比 " + r.fpe, "", "用營收成長推估的明年本益比"),
      o && o.yoy != null ? vtag("📦 訂單 " + sg(o.yoy), o.yoy > 0 ? "up" : o.yoy < 0 ? "down" : "", "用合約負債代替") : vtag("📦 訂單 資料不足", "nd"),
      r.inst5 == null ? vtag("🏦 法人 資料不足", "nd") : vtag("🏦 法人 " + (r.inst5 > 0 ? "買 " : r.inst5 < 0 ? "賣 " : "持平 ") + Math.abs(r.inst5) + "%", cls(r.inst5), "近 5 日買賣超占成交量"),
      r.mgWarn ? vtag("⚠️ 融資還在增", "warn") : null,
      tip("細節", [h("p", {}, r.how), h("p", {}, "進場：" + e.buyWhy + same(e.buyAgree) + "。停損從進場區上緣算 " + e.loss + "%。超過 " + e.chase + " 停損會太大或空間不夠。"),
      e.exits.map(function (z, i) { return h("p", {}, "出場 " + (i + 1) + "：" + z.px + "（" + sg(z.up) + "），斐波 " + z.fib + same(z.agree)); }),
      h("p", {}, "從高點跌 " + Math.abs(r.drop) + "%，已從低點 " + r.low + " 漲 " + r.gain + "%（跌幅收復 " + r.back + "%）。"),
      h("p", {}, "營收單月年增 " + sg(r.yoy) + "、累計 " + sg(r.cyoy) + "，前三季 EPS " + r.eps9 + "。"),
      h("p", {}, "訂單（合約負債）" + (o ? o.q + " " + o.v + " 億" + (o.yoy == null ? "，去年同期資料不足" : "，年增 " + sg(o.yoy)) : "：資料不足") + "。")], "rb" + r.code)));
}
function reboundBox() {
  var R = MARKET.rebound, box = h("div", {});
  if (!R) { box.appendChild(h("p", {class: "note"}, "跌深好股名單還沒產生（下一次盤後更新後出現）。")); return box; }
  var by = function (s) { return R.rows.filter(function (r) { return r.stage === s; }); }, SS = ["turn", "confirm", "base"], IC = {turn: "🌱 ", confirm: "✅ ", base: "🛌 "};
  var INFO = {turn: "站上 5 日線、5 日線上彎、MACD 回升", confirm: "已站上月線又有量，位置比較高", base: "這幾天沒再破底，等轉強"}, CAP = 10;
  if (R.provisional) box.appendChild(h("p", {class: "warn"}, "⏳ " + md(R.date) + " 暫定價"));
  var cur = SS.indexOf(state.rbStage) >= 0 ? state.rbStage : SS.filter(function (s) { return by(s).length; })[0] || "turn";
  box.appendChild(h("div", {class: "stgb"}, SS.map(function (s) {
    return h("button", {class: s === cur ? "on" : "", "aria-pressed": s === cur ? "true" : "false", style: "flex:1 1 0", onclick: function () { state.rbStage = s; render(true); }}, h("b", {}, by(s).length), IC[s] + R.names[s]); })));
  box.appendChild(h("p", {class: "note"}, INFO[cur] + "。價位照規則算，不是買賣建議。"));
  box.appendChild(tip("圖怎麼看", h("div", {}, h("p", {}, "一條線是停損到出場：虛線塊＝停損、藍色＝進場區、紅線＝出場 1、2、3，黑色箭頭＝現在價。點線＝要先站上的價位。"),
    h("p", {}, "買賣現股用（整張或零股）。" + R.date + " 收盤，價位每天重算。盤中到支撐、跌破停損、突破壓力會推到 📈反彈訊號，每檔每個價位一天一次。")), "rbhow"));
  var a = by(cur);
  if (!a.length) box.appendChild(h("p", {class: "nd0"}, "今天沒有"));
  a.slice(0, CAP).forEach(function (r) { box.appendChild(reboundCard(r)); });
  if (a.length > CAP) box.appendChild(foldBox("更多", R.names[cur] + "其他 " + (a.length - CAP) + " 檔", "", false, h("div", {}, a.slice(CAP).map(reboundCard))));
  var names = function (l) { return h("div", {class: "vts"}, l.map(function (x) { return vtag(x.code + " " + x.name + (x.miss ? " 缺" + x.miss.join("、") : " " + x.drop + "%"), x.miss ? "nd" : "down"); })); };
  if (R.falling.length) box.appendChild(foldBox("先別碰", "還在探底 " + R.falling.length + " 檔", "近 2 天還在破底", false, names(R.falling)));
  if (R.gone.length) box.appendChild(foldBox("不追", "已漲過一半 " + R.gone.length + " 檔", "跌幅已收復 50% 以上", false, names(R.gone)));
  if (R.nodata.length) box.appendChild(foldBox("資料不足", "業績查不到 " + R.nodata.length + " 檔", "沒有放進名單", false, names(R.nodata)));
  var T = R.track || {}, li = function (x) { return h("li", {}, x); };
  box.appendChild(foldBox("紀錄", "上線後實際結果", T.n ? T.n + " 筆・勝率 " + T.win + "%・平均 " + fp(T.avg) : "累積中", false,
    h("div", {}, winHead(), winRow("已結束", {n: T.n, win: T.win, avg: T.avg}, 20), h("div", {class: "vts"}, vtag("記錄 " + (T.days || 0) + " 天"), vtag("進行中 " + (T.open || 0) + " 筆"), vtag("沒買到 " + (T.miss || 0) + " 筆")),
      tip("怎麼算", "每檔第一次轉強而且沒超過不追價後，隔天在不追價以下進場，碰到參考停損或出場 1 就出場，最多抱 20 個交易日，已扣成本。", "rbtrack"))));
  box.appendChild(foldBox("說明", "怎麼選、怎麼算", "", false, h("ul", {class: "small"}, [
    li("好股：前三季賺錢、單月營收年增不是負的、營收成長 5% 以上、EPS 沒有退步、明年本益比約 5～20 倍，跟波段推薦同一套；處置、注意、全額交割不列。"),
    li("跌過頭：近 20 日低點比之前 60 日高點低 20% 以上，而且近 15 日 RSI 曾到 35 以下。"),
    li("參考進場：已反彈 8% 以上的，等反彈回檔到斐波 0.5～0.618；還沒反彈的，用低點到低點上方 3%。"),
    li("參考停損：波段低點再低 1%，但從進場區上緣算最多賠 10%。跳空跌破時實際會賠得比較多。"),
    li("不追價：高過這裡，停損會超過 10%，或到參考出場的空間不到停損的 1.5 倍。"),
    li("參考出場：這段跌幅回升斐波 0.382、0.5、0.618 的位置。寫「近月線、季線、前高、前低」表示兩種算法指到同一個價位。"),
    li("推播：只推已轉強或近 10 天轉強過的股票，送到 📈反彈訊號；移出名單後不再提醒。"),
    li("訂單：官方沒有個股訂單數字，用季報的合約負債（客戶先付的訂金）代替。公司沒有單獨列出就是資料不足，不代表沒訂單。"),
    li("明年本益比是用營收成長推估，不是法人預估。")])));
  return box;
}
function nowTpe() { return new Date().toLocaleString("sv-SE", {timeZone: "Asia/Taipei"}).slice(0, 16); }   // "2027-01-04 09:05"
// 休市日和開盤前沒有新報價是正常的；只有候選日開盤後還停在舊日期、或收盤資料已經比它新，才算停擺（2027-01-02）
function liveStalled(P, L, dataDate, now) {
  if (!L || !L.date || L.date === now.slice(0, 10)) return false;
  return (dataDate && L.date < dataDate) || !!(P && P.tradeDate === now.slice(0, 10) && now.slice(11) >= "09:05");
}
function picksTitle(P, now) {   // 週末、假日和前一晚看到的是下一個交易日的名單
  var d = P && P.tradeDate; if (!d || d <= now.slice(0, 10)) return "今日候選";
  return md(d) + "（" + "日一二三四五六"[new Date(d + "T00:00:00Z").getUTCDay()] + "）候選";
}
// 大盤偏空那句：正式選股（候選日當天早上）做過就只講結果，不再說「會取消」
function biasMsg(P, sc, now) {
  var of = P && P.outlookFilter;
  if (of && of.before > of.after) return of.after ? "🔴 大盤偏空：做多候選 " + of.before + " → " + of.after + " 檔" : "🔴 大盤偏空，今天不做多（取消 " + of.before + " 檔）";
  if (sc > -30 || (P && P.tradeDate && ((P.generatedAt || "") >= P.tradeDate + "T05:00" || now >= P.tradeDate + " 09:00"))) return "";
  return "⚠️ 大盤偏空（" + sc + "）：" + (P && P.tradeDate ? md(P.tradeDate) + " " : "") + "早上 06:05 重選時還在 -30 以下，做多會全部取消";
}
function renderPicks() {
  var box = h("section", {});
  box.appendChild(h("h2", {class: "ptitle"}, picksTitle(PICKS, nowTpe())));
  box.appendChild(h("div", {class: "vts"}, PICKS && PICKS.tradeDate ? vtag("📅 " + md(PICKS.tradeDate) + " 用", "", "候選日 " + PICKS.tradeDate) : null,
    vtag("資料 " + md(MARKET.dataDate), "", "資料日 " + (MARKET.dataDate || "—")), vtag("更新 " + (MARKET.updated ? MARKET.updated.slice(5).replace("-", "/") : "—"), "", "更新 " + (MARKET.updated || "—")),
    liveStalled(PICKS, LIVE, MARKET.dataDate, nowTpe()) ? vtag("⚠️ 即時停在 " + md(LIVE.date), "warn") : null));
  box.appendChild(h("div", {id: "live-breadth"}));
  var on = subNav("picks", box, [["c", "當沖"], ["rb", "📉 跌深好股"], ["intra", "⚡ 盤中篩選"], ["on", "🌙 隔日沖"], ["rv", "📊 績效・檢討"], ["sh", "👻 影子計劃"]]);
  var title = {rb: "跌深好股", intra: "盤中篩選", on: "隔日沖", rv: "績效・檢討", sh: "影子計劃"}[state.sub.picks];
  if (title) box.querySelector(".ptitle").textContent = title;
  if (on("rb")) { box.appendChild(reboundBox()); return box; }
  if (on("intra")) { box.appendChild(intraBox()); return box; }
  if (on("on")) { box.appendChild(overnightBox()); return box; }
  if (on("sh")) { loadExtra(); box.appendChild(shadowPage()); return box; }
  if (on("rv")) { loadExtra();  // 2026-12-25 手機版面：各策略比較放最前，其餘收成一列一項、列上直接看重點數字
    var PP = MARKET.paper || {}, hasAcc = (PP.accounts || []).length > 0;
    var ab = accountsBox(); if (ab) box.appendChild(ab);
    if (!hasAcc) { var eq0 = equityBox(); if (eq0) box.appendChild(eq0); }
    var lastC = (PP.curve || []).slice(-1)[0], S0 = PERF && PERF.summary && PERF.summary.all;
    box.appendChild(foldBox("每天", "盤後檢討", lastC ? md(lastC.date) + " 共用帳戶 " + money(lastC.net) + " 元" : "當日進出場・分行情・最近交易", false,
      REVIEW ? reviewBox() : h("p", {class: "note"}, "檢討資料載入中…")));
    box.appendChild(foldBox("明細", "做多候選逐筆", S0 ? S0.trades + " 筆・勝率 " + (S0.winRate == null ? "—" : S0.winRate + "%") + "・平均 " + fp(S0.avg) : "勝率・盈虧比・逐筆明細", false,
      PERF ? perfBox() : h("p", {class: "note"}, "績效資料載入中…")));
    if (SIG) box.appendChild(sigBox());
    if (PERF) { var sw = signalWatchBox(); if (sw) box.appendChild(sw); var wb = watchBox(); if (wb) box.appendChild(wb); }
    var cpt = corePerfTable();
    if (cpt) box.appendChild(foldBox("對照", "共用帳戶", hasAcc ? fp(PP.retPct) + "・" + PP.trades + " 筆・勝率 " + PP.winRate + "%" : "各類訊號一表・影子對照", !hasAcc,
      h("div", {}, hasAcc ? equityBox() : null, cpt)));
    box.appendChild(rulesBox()); return box; }
  // 首屏多空檔數：左多右空；大盤偏向看下面「大盤預估」那一格，不重複寫
  (function () {
    var lp = (PICKS && PICKS.picks) || [], sp = (PICKS && PICKS.shorts) || [];
    var topScore = function (list, side) {
      return list.length ? Math.max.apply(null, list.map(function (x) { return candScore(x, side).score; })) : null;
    };
    var nearCnt = function (list) {
      if (!liveFresh() || !LIVE.quotes) return null;
      return list.filter(function (x) {
        var q = LIVE.quotes[x.symbol];
        return q && q.p != null && x.entryPrice && Math.abs(q.p / x.entryPrice - 1) * 100 <= 0.5;
      }).length;
    };
    var sideBox = function (cls2, lab, list, side) {
      var ts = topScore(list, side), nc = nearCnt(list);
      return h("div", {class: "balside " + cls2},
        h("div", {class: "ballab"}, lab),
        h("div", {class: "balnum"}, list.length + " 檔"),
        h("div", {class: "balmeta"}, "最高 " + (ts == null ? "—" : ts + " 分")),
        nc == null ? null : h("div", {class: "balmeta"}, "🎯 接近 " + nc + " 檔"));
    };
    box.appendChild(h("div", {class: "balmeter"},
      sideBox("long", "🔴 做多", lp, "long"),
      sideBox("short", "做空 🟢", sp, "short")));
  })();
  var OL = MARKET.outlook;
  if (OL && OL.bias) {
    var cutMsg = biasMsg(PICKS, OL.bias.score, nowTpe()), cut = PICKS && PICKS.outlookFilter && PICKS.outlookFilter.cut || [];
    if (cutMsg) box.appendChild(h("p", {class: "warn"}, cutMsg));
    if (cutMsg && cut.length) box.appendChild(tip("取消的是哪幾檔", h("div", {class: "vts"}, cut.map(function (c) { return h("button", {class: "vt", style: "border:0;font:inherit;font-size:12.5px;cursor:pointer", onclick: function () { if (BY_CODE[c]) openDetail(c); }}, c + " " + nameOf(c).replace(c, "")); })), "bcut"));
  }
  // 狀態格：一格一件事，點了到那一頁（2026-12-31 取代整排文字）
  var PP = MARKET.paper, ON = MARKET.ov && MARKET.ov.overnight && MARKET.ov.overnight.today, qt = h("div", {class: "qt"});
  var toSub = function (k) { return function () { goPicksSub(k); }; };
  if (OL && OL.bias) qt.appendChild(h("button", {onclick: function () { goTab("outlook"); }}, h("span", {class: "tag"}, "📊 大盤預估 ›"),
    h("b", {class: cls(OL.bias.score)}, OL.bias.label + " " + (OL.bias.score > 0 ? "+" : "") + OL.bias.score),
    h("div", {class: "biasbar"}, h("i", {style: "left:" + pc1((OL.bias.score + 100) / 2)})), h("div", {class: "biaslab"}, h("span", {}, "空"), h("span", {}, "多"))));
  if (PP) qt.appendChild(h("button", {onclick: toSub("rv")}, h("span", {class: "tag"}, "🧪 紙上模擬 ›"), h("b", {class: cls(PP.retPct)}, fp(PP.retPct)),
    h("span", {class: "tag"}, PP.trades + " 筆・最大回落 " + PP.maxDD + "%")));
  if (ON && ON.rows && ON.rows.length) qt.appendChild(h("button", {onclick: toSub("on")}, h("span", {class: "tag"}, "🌙 隔日沖名單 ›"), h("b", {}, ON.rows.length + " 檔"),
    h("span", {class: "tag"}, Object.keys(MARKET.ov.overnight.names || {}).map(function (k) { var n = ON.rows.filter(function (r) { return r.k === k; }).length; return n ? MARKET.ov.overnight.names[k] + " " + n : ""; }).filter(Boolean).join("・"))));
  qt.appendChild(h("a", {href: "strategies.html"}, h("span", {class: "tag"}, "📚 九策略 ›"), h("b", {}, "名單與績效"), h("span", {class: "tag"}, "只記錄・不推播")));
  box.appendChild(qt);
  if (!PICKS) { box.appendChild(h("p", {class: "note"}, "還沒有 picks.json（等第一次 screen 執行後產生）。")); return box; }
  if (PICKS.reason) box.appendChild(h("p", {class: "note"}, PICKS.reason));
  (PICKS.warnings || []).forEach(function (w) {  // 大盤偏空那句上面已經講了，不重複
    if (!(OL && OL.bias && w.indexOf("大盤預估") === 0)) box.appendChild(h("p", {class: "warn"}, "⚠️ " + w)); });
  if (!PICKS.picks.length && !PICKS.shorts.length) box.appendChild(h("p", {class: "note"}, PICKS.reason ? "今天資料不足、暫不出候選。" : "今天沒有任何一檔通過全部條件。"));

// 優先分數＋通過項數（2026-12-24 顯示排序，不改選股）：既有欄位透明計分
function candScore(x, side) {
  var stopPct = x.entryPrice ? Math.abs(x.entryPrice - x.stopPrice) / x.entryPrice * 100 : 99;
  var checks = [
    ["風報≥1.2", x.riskReward != null && x.riskReward >= 1.2],
    ["停損≤3.5%", stopPct <= 3.5],
    ["量比≥1.5", (x.volumeRatio || 0) >= 1.5],
    ["成交值≥1億", (x.turnoverYi || 0) >= 1],
    ["位置不過熱", x.fibPos == null || (side === "short" ? x.fibPos >= 0.2 : x.fibPos <= 0.85)],
    ["MA20乖離≤15%", x.ma20Dev == null || Math.abs(x.ma20Dev) <= 15],
    ["標籤≥2", (x.tags || []).length >= 2],
    ["目標有空間", side === "short" || x.tgtHiPct == null || x.tgtHiPct <= 0],
    ["振幅≤6%", x.amp5 == null || x.amp5 <= 6],
    ["流動性足", !x.posMax || x.posMax[0] >= 100]];
  var pass = checks.filter(function (c) { return c[1]; }).length;
  var score = Math.round(Math.min(x.riskReward || 0, 2.5) / 2.5 * 30 + Math.min(x.volumeRatio || 0, 3) / 3 * 20 +
    Math.min(x.turnoverYi || 0, 10) / 10 * 15 + Math.max(0, 3.5 - stopPct) / 3.5 * 15 + pass / checks.length * 20);
  return {checks: checks, score: score, pass: pass, total: checks.length, stopPct: stopPct,
          fail: checks.filter(function (c) { return !c[1]; }).map(function (c) { return c[0]; })};
}
function entryChecklist(x) {
  var key = "dt_check_" + (PICKS.tradeDate || "") + "_" + x.symbol, saved = [];
  try { saved = JSON.parse(localStorage.getItem(key) || "[]"); } catch (e) {}
  var items = ["價格在計畫區間，沒超過追價上限／追空下限", "量能方向對：回踩量縮、反彈量縮，突破帶量",
    "停損價先寫好，到了就走、不攤平", "筆數沒超上限，連虧 2 筆停手", "這檔今天還沒做過（每檔只做第一筆）",
    "出場模式先選好：停利一全出，或移停損到成本拚停利二"];
  var box = h("div", {class: "tag", style: "white-space:normal;text-align:left"});
  var head = h("b", {}, "進場前 30 秒檢查 " + saved.length + "/6");
  box.appendChild(head);
  items.forEach(function (t, i) {
    var cb = h("input", {type: "checkbox"});
    cb.checked = saved.indexOf(i) >= 0;
    cb.addEventListener("change", function () {
      saved = cb.checked ? saved.concat([i]) : saved.filter(function (v) { return v !== i; });
      try { localStorage.setItem(key, JSON.stringify(saved)); } catch (e) {}
      head.textContent = "進場前 30 秒檢查 " + saved.length + "/6" + (saved.length === 6 ? " ✅全過可進場確認" : "（還沒全過就先等）");
    });
    box.appendChild(h("label", {style: "display:block;padding:2px 0"}, cb, " " + t));
  });
  return box;
}
// 候選卡（2026-12-31）：價位尺＋四格數字＋通過項數圓點；細節收在「更多」
function candCard(x, side) {
  var s = BY_CODE[x.symbol], m = s && s.m, cs = candScore(x, side), sh = side === "short", low = x.riskReward != null && x.riskReward < 1.2, q = quoteOf(x.symbol);
  var ref = x.prevClose != null ? x.prevClose : m && m.close != null ? m.close : null, far = function (v) { return x.entryPrice && v != null ? sgp((v / x.entryPrice - 1) * 100) : null; };
  var opn = x.openMin != null ? (x.openHi != null ? x.openHi : x.openMax) : null, tm = MARKET.picksTm && MARKET.picksTm[x.symbol];
  var more = tip("更多", [
    h("p", {}, x.reason),
    (x.tags || []).length ? h("div", {class: "vts"}, x.tags.map(function (t) { return vtag(t); })) : null,
    cs.fail.length ? h("p", {}, "未過：" + cs.fail.join("、")) : null,
    x.gradeWhy && x.gradeWhy.length ? h("p", {}, "分級依據：" + x.gradeWhy.join("、") + "。盤勢看的是台股收盤四項，跟上面的大盤預估不同套，方向可能相反。只記錄，不影響入選。") : null,
    opn != null ? h("p", {}, "開盤要在 " + f2(x.openMin) + "～" + f2(opn) + " 才做（昨收 " + f2(x.prevClose) + "）；開低不做，開到 " + f2(x.entryPrice) + " 以上算跳空不追。" + (opn <= x.openMin ? "昨天收最高，等於只剩平盤開出才做。" : "")) : null,
    x.posMax ? h("p", {}, "單筆上限約 " + fi(x.posMax[0]) + "～" + fi(x.posMax[1]) + " 萬（近 5 日均成交值的 1%～2%）") : null,
    x.atr14 ? h("p", {}, "ATR14 " + f2(x.atr14) + "，ATR 停損 " + f2(x.atrStop) + "，1% 風險約 " + fi(x.atrShares) + " 股（約 " + x.atrNotionalWan + " 萬）") : null,
    x.fibZone ? h("p", {}, "斐波" + x.fibZone + " " + f2(x.fibPos) + "・離月線 " + fp(x.ma20Dev) + (x.tgtHiPct != null ? "・目標距 60 日高 " + fp(x.tgtHiPct) : "") + "・量比 " + f2(x.volumeRatio) + (x.turnoverRate != null ? "・周轉 " + f2(x.turnoverRate) + "%" : "") +
      (x.qualityTier ? "・品質" + x.qualityTier : "") + (x.candleQ != null ? "・K 棒品質 " + x.candleQ : "") + (x.rotBonus ? "・輪替 +" + f2(x.rotBonus) : "") + "（只標記，不計分）") : null,
    tm ? h("div", {}, h("p", {}, "模擬一萬次，先碰到哪個價位："), outcomeBar(tm.target, tm.stop, tm.neither)) : null,
    entryChecklist(x)], "cd" + side + x.symbol);
  return h("div", {class: "card vc" + (low ? " dim" : ""), onclick: function () { openDetail(x.symbol, side); }},
    h("div", {class: "vch"}, h("div", {}, h("span", {class: "nm"}, x.symbol + " " + x.name), " ", h("span", {class: "tag"}, x.sector || ""), " ", dispBadge(m), (x.tags || []).indexOf("可能進處置") >= 0 && !(m && m.disp && m.disp.st) ? h("span", {class: "badge"}, "可能進處置") : null),
      h("div", {class: "pr"}, h("b", {"data-lp": x.symbol, class: q ? cls(q.chg) : ""}, q ? f2(q.p) : f2(ref)), h("div", {class: "small " + (q ? cls(q.chg) : "tag"), "data-lc": x.symbol}, q ? sgp(q.chg, 2) : "昨收"))),
    priceScale({code: x.symbol, now: q ? +Number(q.p).toFixed(2) : ref, nowLab: q ? "現價" : "昨收", stop: x.stopPrice, lo: x.entryPrice, hi: x.entryPrice, label: x.name, marks: [{px: x.targetPrice, c: sh ? "down" : "up", t: "目標"}]}),
    pxCells([["🛑 停損", f2(x.stopPrice), far(x.stopPrice), sh ? "up" : "down"], [sh ? "🎯 空進" : "🎯 進場", f2(x.entryPrice), null, "en"], ["🏁 目標", f2(x.targetPrice), far(x.targetPrice), sh ? "down" : "up"],
      ["⚖️ 風報", f2(x.riskReward), low ? "⚠️ 不進" : null]]),
    h("div", {class: "vts"}, x.grade ? vtag(x.grade + " 級", "key", "只記錄，不影響入選") : null, x.stage && x.stage !== "其他" ? vtag(x.stage) : null, x.instType && x.instType !== "不明顯" ? vtag(x.instType + (x.instType === "疑似被動大單" ? "（推估）" : "")) : null, 
      opn != null ? vtag("🔔 開盤 " + f2(x.openMin) + (opn > x.openMin ? "～" + f2(opn) : "") + " 才做") : null, h("span", {"data-lv": x.symbol, class: "vt", style: "display:none"}),
      cs.stopPct > 3.5 ? vtag("🛑 停損太遠 " + cs.stopPct.toFixed(1) + "%", "warn") : null, !sh && (x.fibZone === "高檔" || (x.ma20Dev != null && x.ma20Dev > 15)) ? vtag("⚠️ 位置偏高，減半倉", "warn") : null),
    h("div", {class: "vts small", style: "align-items:center;margin-bottom:0"}, h("b", {}, "優先 " + cs.score), checkDots(cs.checks), cs.pass + "/" + cs.total, more));
}
  var srt = function (list, side) { return list.slice().sort(function (a, b) { return candScore(b, side).score - candScore(a, side).score; }); };
  [["long", "🔴 做多候選", PICKS.picks, PICKS.longObserve, "回測還看不出優勢，所以盤中不發進場提醒，績效照常記錄。"],
   ["short", "🟢 做空候選", PICKS.shorts, PICKS.shortObserve, "盤中不發進出場提醒，績效照常記錄。竭盡缺口做空不受影響。"]].forEach(function (g) {
    if (!g[2].length && g[0] === "short") return;
    box.appendChild(h("div", {class: "vts", style: "align-items:center;margin-top:12px"}, h("b", {style: "font-size:17px;margin-right:4px"}, g[1] + " " + g[2].length + " 檔"),
      g[3] && g[2].length ? vtag("👁️ 只觀察・不推播", "warn") : null, g[3] && g[2].length && g[0] === "long" ? vtag("還沒證明有優勢", "warn") : null, g[3] && g[2].length ? tip("為什麼", g[4], "obs" + g[0]) : null));
    if (!g[2].length) box.appendChild(h("p", {class: "nd0"}, "今天沒有"));
    srt(g[2], g[0]).forEach(function (x) { box.appendChild(candCard(x, g[0])); });
  });
  box.appendChild(gapBox());
  if (PICKS.picks.length || PICKS.shorts.length) box.appendChild(tip("圖怎麼看", h("div", {}, h("p", {}, "虛線塊＝停損、藍線＝進場、紅或綠線＝目標，黑色箭頭＝現在價。做空的停損在右邊、目標在左邊。"),
    h("p", {}, "圓點是 10 項檢查，實心＝通過。⚖️ 指標與量價確認才進場，停損照計畫、不追價。點卡片看 K 線。")), "cdhow"));
  return box;
}

// ---------- 竭盡缺口做空（舊：開盤跳空做空） ----------
function gapBox() {
  // 只在當天有開盤跳空做空單時顯示簡表（規則說明已移除，避免版面太滿）
  var G = PICKS && PICKS.gap;
  var today = G && LIVE && LIVE.date === PICKS.tradeDate ? (LIVE.events || []).filter(function (e) { return e.type === "gap" && e.side === "short"; }) : [];
  if (!today.length) return document.createTextNode("");
  var box = h("div", {class: "card flat"}, h("h3", {}, G.rules && G.rules.short_mode === "exhaust" ? "🎯 竭盡缺口做空" : "🎯 開盤跳空做空"));
  var t = h("table", {class: "tbl picks"}, h("tr", {}, h("th", {}, "股票"), h("th", {}, "進場"), h("th", {}, "現價"), h("th", {}, "損益")));
  today.forEach(function (e) {
    var q = (LIVE.quotes || {})[e.code], z = q && q.p, r = z ? (e.z / z - 1) * 100 : null;
    t.appendChild(h("tr", {onclick: BY_CODE[e.code] ? function () { openDetail(e.code); } : null},
      h("td", {class: "stk"}, h("b", {}, e.code), " " + e.name),
      h("td", {}, f2(e.z), h("div", {class: "tag " + cls(e.pct)}, fp(e.pct))), h("td", {}, z ? f2(z) : "—"),
      h("td", {class: cls(r)}, r == null ? "—" : fp(r))));
  });
  box.appendChild(h("div", {class: "wrap"}, t));
  return box;
}

// ---------- 訊號績效看板（累積勝率、期望值） ----------

function cumChart(groups) {
  var gs = groups.filter(function (g) { return g.cum && g.cum.length > 1 && !/_x$/.test(g.kind); });   // _x＝隔日沖買不到的對照組，不畫進績效曲線
  if (!gs.length) return null;
  var W = 640, H = 180, pad = 28;
  var all = gs.flatMap(function (g) { return g.cum.map(function (p) { return p[1]; }); });
  var lo = Math.min(0, Math.min.apply(null, all)), hi = Math.max(0, Math.max.apply(null, all));
  var n = Math.max.apply(null, gs.map(function (g) { return g.cum.length; }));
  var X = function (i) { return pad + i / Math.max(n - 1, 1) * (W - pad * 2); };
  var Y = function (v) { return H - pad - (v - lo) / ((hi - lo) || 1) * (H - pad * 2); };
  var colors = ["#e03131", "#2b8a3e", "#1c7ed6", "#f08c00", "#ae3ec9", "#0ca678", "#e64980", "#868e96"];
  var svg = '<svg viewBox="0 0 ' + W + ' ' + H + '" class="chart" role="img" aria-label="訊號累積報酬曲線">';
  svg += '<line x1="' + pad + '" y1="' + Y(0) + '" x2="' + (W - pad) + '" y2="' + Y(0) + '" stroke="var(--line)"/>';
  svg += '<text x="2" y="' + (Y(hi) + 4) + '" font-size="11" fill="var(--mute)">' + hi.toFixed(0) + '%</text>';
  svg += '<text x="2" y="' + (Y(lo) + 4) + '" font-size="11" fill="var(--mute)">' + lo.toFixed(0) + '%</text>';
  gs.forEach(function (g, gi) {
    var pts = g.cum.map(function (p, i) { return X(i).toFixed(1) + "," + Y(p[1]).toFixed(1); }).join(" ");
    svg += '<polyline points="' + pts + '" fill="none" stroke="' + colors[gi % colors.length] + '" stroke-width="2"/>';
  });
  svg += "</svg>";
  var legend = gs.map(function (g, gi) {
    return '<span style="color:' + colors[gi % colors.length] + '">■</span> ' + g.label + (g.side === "short" ? "空" : "多") +
      " " + (g.cum[g.cum.length - 1][1] > 0 ? "+" : "") + g.cum[g.cum.length - 1][1] + "%";
  }).join("　");
  var d = h("div", {});
  d.innerHTML = "<h4>累積報酬曲線（每筆報酬直接加總，扣成本）</h4>" + svg + '<p class="note">' + legend + "</p>";
  return d;
}

function sigRowsBox(date) {
  var rows = (SIG && SIG.rows || []).filter(function (r) { return !date || r.date === date; }).slice(-40).reverse();
  if (!rows.length) return null;
  var lab = {flow: "大單打入", pick: "盤中選股", streak: "大單連買/連賣", ob_ratio: "開盤內外盤（觀察）", smc: "SMC 影子"};
  var box = h("div", {}, h("h4", {}, date ? "當日盤中訊號（點個股看畫面）" : "最近訊號（點個股看畫面）"));
  rows.forEach(function (r) {
    box.appendChild(h("div", {class: "srow", style: "padding:7px 12px;margin:4px 0", onclick: function () { if (BY_CODE[r.code]) openDetail(r.code, r.side); }},
      h("div", {class: "sl"}, h("div", {}, h("b", {}, r.code), " " + (r.name || "")),
        h("div", {class: "tag"}, md(r.date) + " " + (r.t || "").slice(0, 5) + "・" + (lab[r.kind] || String(r.kind).replace(/^sig_/, "策略訊號 ")) + "・" + (r.side === "short" ? "空" : "多"))),
      h("div", {class: "sr"}, h("b", {class: cls(r.ret)}, fp(r.ret)))));
  });
  return box;
}

function soxChart(series) {
  if (!series || series.length < 2) return null;
  var W = 640, H = 150, pad = 30;
  var lo = Math.min.apply(null, series), hi = Math.max.apply(null, series);
  var X = function (i) { return pad + i / (series.length - 1) * (W - pad * 2); };
  var Y = function (v) { return H - 22 - (v - lo) / ((hi - lo) || 1) * (H - 44); };
  var last = series[series.length - 1], first = series[0];
  var col = last >= first ? "var(--up)" : "var(--down)";
  var pts = series.map(function (v, i) { return X(i).toFixed(1) + "," + Y(v).toFixed(1); }).join(" ");
  var d = h("div", {});
  d.innerHTML = "<h4>費半近 " + series.length + " 日</h4>" +
    '<svg viewBox="0 0 ' + W + ' ' + H + '" class="chart" role="img" aria-label="費城半導體指數走勢">' +
    '<polyline points="' + pts + '" fill="none" stroke="' + col + '" stroke-width="2"/>' +
    '<text x="2" y="' + (Y(hi) + 4) + '" font-size="11" fill="var(--mute)">' + Math.round(hi) + "</text>" +
    '<text x="2" y="' + (Y(lo) + 4) + '" font-size="11" fill="var(--mute)">' + Math.round(lo) + "</text></svg>";
  return d;
}
function sigBox(open) {
  if (!SIG || !(SIG.groups || []).length) return document.createTextNode("");
  var cell = function (x) {
    if (!x || !x.n) return h("td", {}, "—");
    return h("td", {}, h("b", {class: cls(x.avg)}, fp(x.avg)), h("div", {class: "tag"}, x.n + " 筆・勝率 " + x.win + "%" + (x.pf != null ? "・PF " + f2(x.pf) : "") + (x.n < 20 ? "・⚠️ 證據不足" : "")));
  };
  var t = h("table", {class: "tbl picks"}, h("tr", {}, h("th", {}, "訊號"), h("th", {}, "近 " + SIG.recent + " 日"), h("th", {}, "全部（" + SIG.days + " 日）"), h("th", {}, "平均賺／賠")));
  SIG.groups.forEach(function (g) {
    t.appendChild(h("tr", {style: "cursor:pointer", title: "點看這類訊號篩出的個股", onclick: function () {
      var old = document.getElementById("sigDetail"); if (old) old.remove();
      var rows = (SIG.rows || []).filter(function (r) { return r.kind === g.kind && r.side === g.side; }).slice(-30).reverse();
      var d = h("div", {id: "sigDetail"}, h("h4", {}, g.label + "（" + (g.side === "short" ? "空" : "多") + "）篩出的個股 " + rows.length + " 筆"));
      if (!rows.length) d.appendChild(h("p", {class: "note"}, "這類訊號的個股明細累積中（新版開始記錄）。"));
      rows.forEach(function (r) {
        d.appendChild(h("div", {class: "srow", style: "padding:7px 12px;margin:4px 0", onclick: function () { if (BY_CODE[r.code]) openDetail(r.code, r.side); }},
          h("div", {class: "sl"}, h("div", {}, h("b", {}, r.code), " " + (r.name || ""), leaderBadge(r.code)),
            h("div", {class: "tag"}, md(r.date) + " " + (r.t || "").slice(0, 5))),
          h("div", {class: "sr"}, h("b", {class: cls(r.ret)}, fp(r.ret)))));
      });
      t.parentNode.parentNode.appendChild(d);
      d.scrollIntoView({behavior: "smooth", block: "nearest"});
    }}, h("td", {}, g.label, g.kind === "gap" || g.kind === "long" || g.kind.indexOf("on_") === 0 ? null : h("div", {class: "tag"}, g.side === "short" ? "空" : "多")), cell(g.recent), cell(g.all),
      h("td", {}, g.all.n ? h("span", {}, h("span", {class: "up"}, fp(g.all.avgWin)), " ／ ", h("span", {class: "down"}, fp(g.all.avgLoss))) : "—")));
  });
  var tt = null, rows = SIG.groups.filter(function (g) { return g.byTime; });
  if (rows.length) {
    tt = h("table", {class: "tbl picks"}, h("tr", {}, [h("th", {}, "時段")].concat(rows.map(function (g) { return h("th", {}, g.label + (g.side === "short" ? "空" : "多")); }))));
    rows[0].byTime.forEach(function (b, i) {
      tt.appendChild(h("tr", {}, [h("td", {}, b.from + "～" + (b.to === "13:31" ? "13:30" : b.to))].concat(rows.map(function (g) { return cell(g.byTime[i]); }))));
    });
  }
  var inner = h("div", {style: "padding:4px 12px 10px"}, open ? h("p", {class: "note"}, "所有訊號的歷史績效公開統計，自動累積、扣成本後計算。績效不好也會照實顯示——這是本站和報明牌最大的不同。") : null,
    open ? cumChart(SIG.groups) : null, open ? sigRowsBox(null) : null, h("div", {class: "wrap"}, t), tt ? h("h4", {}, "依時段（大單、盤中選股、連買連賣）") : null, tt ? h("div", {class: "wrap"}, tt) : null,
      h("p", {class: "note"}, "每格是每筆平均報酬（＝期望值，已扣成本）與筆數、勝率、獲利因子 PF（總賺 ÷ 總賠）。大單打入、盤中選股是訊號價到收盤；做多候選、做空候選、竭盡缺口做空用盤後檢討（每檔 1 張）；做空候選含借券費假設 0.08%；隔日沖是收盤價進、隔日開盤出（扣成本 0.571%，含滑價 0.1%）。開盤內外盤是觀察訊號（09:04 前推估外盤佔比＋特大買單，先記錄不計分）。筆數少時參考價值低。"));
  if (open) return h("div", {class: "ov"}, h("div", {class: "ovh"}, h("h3", {}, "📊 訊號績效公開頁"), h("span", {class: "tag"}, md(SIG.from) + "～" + md(SIG.to) + "・" + SIG.days + " 個交易日")), inner);
  return h("details", {class: "grp"}, h("summary", {}, h("span", {class: "gname"}, h("span", {class: "foldtag"}, "訊號"),
    "訊號績效（" + md(SIG.from) + "～" + md(SIG.to) + "）"),
    h("span", {class: "gsub"}, "各訊號期望值・依時段")), inner);
}


// ---------- 選股績效（做多候選逐筆觸價與累積勝率、盈虧比；資料 data/perf.json） ----------
var PF_RES = {target: "✅ 停利", stop: "🛑 停損", breakeven: "🔒 保本出", trail: "🎯 移動停損", close: "⏹ 收盤出", miss: "⏭ 未觸發", gap: "⤴ 跳空不追", openskip: "🚫 開盤不符", nodata: "— 無資料"};
function pfNum(x) { return x == null ? "—" : String(+(+x).toFixed(2)); }
function pfPct(n, d) { return d ? Math.round(n / d * 100) + "%" : "—"; }
function pfCurve(daily) {
  var pts = (daily || []).filter(function (d) { return d.trades; });
  if (pts.length < 2) return null;
  var W = 640, H = 170, pad = 34;
  var vs = [0].concat(pts.map(function (d) { return d.cum; }));
  var lo = Math.min.apply(null, vs), hi = Math.max.apply(null, vs);
  var X = function (i) { return pad + i / (pts.length - 1) * (W - pad * 2); };
  var Y = function (v) { return H - 24 - (v - lo) / ((hi - lo) || 1) * (H - 44); };
  var last = pts[pts.length - 1].cum, col = last >= 0 ? "var(--up)" : "var(--down)";
  var svg = '<svg viewBox="0 0 ' + W + ' ' + H + '" class="chart" role="img" aria-label="選股累積報酬">' +
    '<line x1="' + pad + '" y1="' + Y(0) + '" x2="' + (W - pad) + '" y2="' + Y(0) + '" stroke="var(--line)"/>' +
    '<polyline points="' + pts.map(function (d, i) { return X(i).toFixed(1) + "," + Y(d.cum).toFixed(1); }).join(" ") + '" fill="none" stroke="' + col + '" stroke-width="2.5"/>' +
    pts.map(function (d, i) { return '<circle cx="' + X(i).toFixed(1) + '" cy="' + Y(d.cum).toFixed(1) + '" r="3" fill="' + col + '"/>'; }).join("") +
    '<text x="2" y="' + (Y(hi) + 5) + '" font-size="14" fill="var(--mute)">' + hi.toFixed(1) + '%</text>' +
    '<text x="2" y="' + (Y(lo) + 5) + '" font-size="14" fill="var(--mute)">' + lo.toFixed(1) + '%</text>' +
    '<text x="' + pad + '" y="' + (H - 4) + '" font-size="14" fill="var(--mute)">' + md(pts[0].date) + '</text>' +
    '<text x="' + (W - pad) + '" y="' + (H - 4) + '" font-size="14" fill="var(--mute)" text-anchor="end">' + md(pts[pts.length - 1].date) + "</text></svg>";
  var d = h("div", {});
  d.innerHTML = "<h4>累積報酬（每筆淨報酬直接加總）</h4>" + svg;
  return d;
}
function pfGroupTable(title, groups, note) {
  if (!(groups || []).length) return null;
  var t = h("table", {class: "tbl"}, h("tr", {}, h("th", {}, "分組"), h("th", {}, "進場/候選"), h("th", {}, "勝率"), h("th", {}, "平均"), h("th", {}, "盈虧比")),
    groups.map(function (g) {
      return h("tr", {}, h("td", {}, g.label + (g.trades < 10 ? "＊" : "")), h("td", {}, g.trades + "/" + g.n),
        h("td", {}, g.winRate == null ? "—" : g.winRate + "%"), h("td", {class: cls(g.avg)}, fp(g.avg)), h("td", {}, f2(g.payoff)));
    }));
  return h("details", {style: "margin:8px 0"}, h("summary", {style: "font-size:15px"}, title), h("div", {class: "wrap"}, t),
    h("p", {class: "note"}, (note ? note + "　" : "") + "＊進場不到 10 筆，樣本小僅供參考。"));
}
function miniFold(title, body) {
  return h("details", {class: "mf"}, h("summary", {}, title), body);
}
function foldBox(tag, title, sub, open, body) {
  // 標籤分組縮合（2026-12-24）：預設只開重點，其餘點標籤列展開
  var d = h("details", {class: "grp"});
  if (open) d.setAttribute("open", "");
  d.appendChild(h("summary", {}, h("span", {class: "gname"}, h("span", {class: "foldtag"}, tag), title),
    sub ? h("span", {class: "gsub"}, sub) : null));
  d.appendChild(h("div", {class: "foldbody"}, body));
  return d;
}
function acSpark(a, P, lo, hi, W, H) {
  // 從 100 萬起算，第一天就有損益才看得出來
  var Y = function (v) { return (3 + (hi - v) / (hi - lo) * (H - 6)).toFixed(1); };
  var pts = [["起始", 0]].concat(a.curve.map(function (c) { return [md(c.date), (c.equity / P.capital - 1) * 100]; }));
  var last = pts.length - 1, X = function (i) { return (3 + i / last * (W - 6)).toFixed(1); }, sp = h("div", {class: "acspark"});
  sp.innerHTML = '<svg viewBox="0 0 ' + W + " " + H + '" style="height:' + H + 'px" preserveAspectRatio="none" role="img" aria-label="' + a.label + " 累積報酬走勢，目前 " + fp(a.retPct) + '">' +
    '<line x1="0" x2="' + W + '" y1="' + Y(0) + '" y2="' + Y(0) + '" class="z"/>' +
    '<polyline points="' + pts.map(function (p, i) { return X(i) + "," + Y(p[1]); }).join(" ") + '"/>' +
    pts.map(function (p, i) { return '<rect x="' + ((i - 0.5) / last * W).toFixed(1) + '" y="0" width="' + (W / last).toFixed(1) + '" height="' + H + '" class="hit"><title>' + p[0] + " " + fp(p[1]) + "</title></rect>"; }).join("") + "</svg>";
  return sp;
}
function acScale(P) {   // 各策略走勢共用同一個刻度，才能直接比高低
  var all = [0];
  (P.accounts || []).forEach(function (a) { a.curve.forEach(function (c) { all.push((c.equity / P.capital - 1) * 100); }); });
  var lo = Math.min.apply(null, all), hi = Math.max.apply(null, all);
  return hi - lo < 1 ? [lo - 0.5, hi + 0.5] : [lo, hi];
}
function accountsBox() {
  // 各策略各自一個 100 萬帳戶（2026-12-25 使用者要求分開算）。一個策略一列；每筆金額各策略不同，所以主要數字放「平均每筆」
  var P = MARKET.paper || {}, A = (P.accounts || []).slice();
  if (!A.length) return null;
  var need = P.minTrades || 20, box = h("div", {class: "card flat rv"}), sc = acScale(P);
  A.sort(function (a, b) { return (b.n ? b.avgPct : -99) - (a.n ? a.avgPct : -99); });
  box.appendChild(h("div", {class: "actitle"}, h("h3", {}, "各策略表現"), h("span", {class: "tag"}, md(A[0].curve[0].date) + "～" + md(A[0].curve[A[0].curve.length - 1].date))));
  if (!A.some(function (a) { return a.enough; })) box.appendChild(h("p", {class: "warn"}, "每個策略都不到 " + need + " 筆，還不能判斷誰比較好。"));
  box.appendChild(h("div", {class: "acrow achd tag"}, h("span", {}, "策略"), h("span", {}, "走勢"), h("span", {}, "平均每筆")));
  A.forEach(function (a) {
    box.appendChild(h("div", {class: "acrow", role: "button", tabindex: "0", title: "點看每一筆",
        onclick: function () { stratModal(Object.assign({}, a, {kind: a.label})); },
        onkeydown: function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); this.click(); } }},
      h("div", {}, h("div", {class: "sname"}, a.label), h("div", {class: "tag"}, a.n + (a.enough ? "" : "/" + need) + " 筆・勝率 " + (a.winRate == null ? "—" : a.winRate + "%")),
        h("div", {class: "acprog", title: "累積到 " + need + " 筆才夠判斷"}, h("i", {style: "width:" + Math.min(100, a.n / need * 100) + "%"}))),
      acSpark(a, P, sc[0], sc[1], 120, 40),
      h("b", {class: "acret " + (a.n ? cls(a.avgPct) : "")}, a.n ? fp(a.avgPct) : "—", h("span", {class: "acgo"}, "›"))));
  });
  box.appendChild(miniFold("怎麼看這些數字", h("div", {class: "note"},
    h("p", {}, "點策略可以看總報酬、獲利因子、最大回落和每一筆。名字下面的橫條是筆數，滿 " + need + " 筆才夠判斷。"),
    h("p", {}, "每個策略各自一個 100 萬帳戶，成本、滑價和停手規則都一樣。每筆金額不同：候選最多約 25 萬、訊號和隔日沖約 5～10 萬，所以用平均每筆比較，不用總報酬。"),
    h("p", {}, "走勢圖都用同一個刻度，虛線是本金。隔日沖漲停、跌停的股票 12/22 起才有買不買得到的紀錄，之前的不算。做多、做空候選的出場先後用日 K 推估，偏樂觀。"))));
  return box;
}
function equityBox() {
  // 績效・模擬合併頁首：權益→分倉，數字只出現一次（策略一表/檢討不再重複）
  var P = MARKET.paper;
  if (!P) return null;
  var hasAcc = (P.accounts || []).length > 0, box = h("div", {class: hasAcc ? "rv" : "card flat rv"});
  if (!hasAcc) box.appendChild(h("h3", {}, "📊 績效・模擬"));
  else box.appendChild(h("p", {class: "note"}, "五個策略共用一個 100 萬，會互相搶額度、一起停手，下面各策略的數字不是獨立成績。"));
  var tiles = [["紙上權益", "NT$" + P.equity.toLocaleString(), (P.pnl > 0 ? "+" : "") + P.pnl.toLocaleString() + " 元", cls(P.pnl)],
    ["報酬", fp(P.retPct), P.oldRetPct != null ? "舊口徑 " + fp(P.oldRetPct) : "", cls(P.retPct)],
    ["筆數・勝率", P.trades + " 筆", "勝率 " + P.winRate + "%", ""],
    ["最大回撤", P.maxDD + "%", "逐筆計算", "down"]];
  box.appendChild(h("div", {class: "rvsum eqsum"}, tiles.map(function (x) {
    return h("div", {}, h("div", {class: "tag"}, x[0]), h("b", {class: x[3], style: "font-size:17px"}, x[1]),
      x[2] ? h("div", {class: "tag"}, x[2]) : null);
  })));
  // 策略三層權重對齊分倉（2026-12-24 平衡調整2）：核心展開、觀察摺疊一行，曝險條＝分倉上限
  var CORE_KEYS = {overnight: 1, longs: 1, shorts: 1, gapShorts: 1};
  var stratRow = function (b, tier) {
    return h("div", {class: "stratrow"},
      h("div", {}, h("span", {class: "sname"}, b.label),
        h("div", {class: "smeta"}, tier + "・上限 ≤" + b.capPct + "%・" + b.n + " 筆・勝率 " +
          (b.winRate == null ? "—" : b.winRate + "%") + "・PF " + (b.pf == null ? "—" : f2(b.pf)) +
          (b.n < 20 ? "・⚠️ 證據不足" : ""))),
      h("b", {class: cls(b.net)}, money(b.net)),
      h("div", {class: "expbar", title: "分倉上限 " + b.capPct + "%"},
        h("i", {class: tier === "核心" ? "core" : "watch", style: "width:" + Math.min(100, b.capPct) + "%"})));
  };
  var coreB = (P.buckets || []).filter(function (b) { return CORE_KEYS[b.key]; });
  var watchB = (P.buckets || []).filter(function (b) { return !CORE_KEYS[b.key]; });
  if (coreB.length && !hasAcc) {
    box.appendChild(h("h4", {}, "🎯 核心策略（版面權重＝資金權重）"));
    coreB.forEach(function (b) { box.appendChild(stratRow(b, "核心")); });
  }
  if (watchB.length) box.appendChild(h("details", {class: "grp"}, h("summary", {}, h("span", {class: "gname"}, h("span", {class: "foldtag"}, "觀察"), "盤中訊號")),
    h("div", {class: "foldbody"}, watchB.map(function (b) { return stratRow(b, "觀察"); }))));
  box.appendChild(h("p", {class: "note"}, "🧺 風控：單筆風險0.75%・單日-1.5%停・連虧2停（已擋 " + (P.gatedSkipped || 0) + " 筆）"));
  return box;
}
function stratModal(r) {
  // 策略彈窗（2026-12-24）：點策略看選出的股＋進出場位子，資料來自紙上 tradesByDay 全部逐筆
  var P = MARKET.paper || {}, rows = [];
  if (r.list) rows = r.list.slice().reverse();   // 獨立帳戶自帶逐筆
  else Object.keys(P.tradesByDay || {}).sort().reverse().forEach(function (d) {
    (P.tradesByDay[d] || []).forEach(function (t) { if (t.kind === r.kind) rows.push(Object.assign({date: d}, t)); });
  });
  var bg = h("div", {class: "sheetbg", onclick: function (e) { if (e.target === bg) bg.remove(); }});
  var sheet = h("div", {class: "sheet"});
  sheet.appendChild(h("div", {class: "top"}, h("h3", {}, r.kind),
    h("button", {class: "x", "aria-label": "關閉", onclick: function () { bg.remove(); }}, "✕")));
  sheet.appendChild(h("p", {class: "note", style: "margin:2px 0 8px"},
    r.n + " 筆・勝率 " + (r.winRate == null ? "—" : r.winRate + "%") + "・平均 " + fp(r.avgPct) +
    "・PF " + (r.pf == null ? "—" : f2(r.pf)) + "・淨 " + money(r.net) + " 元（紙上模擬，點股票看 K 線）"));
  if (r.curve && r.n) {
    var sc = acScale(P), cell = function (lab, val, c) { return h("div", {}, h("div", {class: "tag"}, lab), h("b", {class: c || ""}, val)); };
    sheet.appendChild(h("div", {class: "rvsum acsum"}, cell("總報酬", fp(r.retPct), cls(r.retPct)), cell("獲利因子", r.pf == null ? "—" : f2(r.pf)),
      cell("最大回落", r.maxDD.toFixed(2) + "%")));
    sheet.appendChild(acSpark(r, P, sc[0], sc[1], 300, 64));
    sheet.appendChild(h("p", {class: "tag"}, "獲利因子＝總賺 ÷ 總賠，大於 1 才是賺。"));
  }
  if (!rows.length) sheet.appendChild(h("p", {class: "note"}, "尚無進場紀錄。"));
  else {
    var t = h("table", {class: "tbl"}, h("tr", {}, h("th", {}, "股票"), h("th", {}, "進 → 出"), h("th", {}, "結果")));
    rows.forEach(function (x) {
      t.appendChild(h("tr", {class: BY_CODE[x.code] ? "clk" : "",
          onclick: BY_CODE[x.code] ? function () { bg.remove(); openDetail(x.code); } : null},
        h("td", {}, h("b", {}, x.code), " " + x.name, h("div", {class: "tag"}, md(x.date) + (r.list && x.kind !== r.kind ? "・" + x.kind.replace("隔日沖・", "") : ""))),
        h("td", {}, pfNum(x.entry) + " → " + pfNum(x.exit),
          h("div", {class: "tag"}, (x.whyIn || "") + (x.whyOut ? "・" + x.whyOut : ""))),
        h("td", {class: cls(x.pct)}, fp(x.pct), h("div", {class: "tag"}, money(x.net) + " 元"))));
    });
    sheet.appendChild(h("div", {class: "wrap"}, t));
  }
  bg.appendChild(sheet);
  document.body.appendChild(bg);
}
// ---------- SMC 影子＋凱利倉位＋績效比較圖（2026-12-24，使用者拍板，先觀察） ----------
function smcStats() {
  var gs = (typeof SIG !== "undefined" && SIG && SIG.groups) ? SIG.groups.filter(function (g) { return g.kind === "smc"; }) : [];
  var n = 0, win = 0, sum = 0, cum = [];
  gs.forEach(function (g) {
    var a = g.all || {}; n += a.n || 0; win += Math.round((a.win || 0) * (a.n || 0) / 100); sum += a.sum || 0;
    (g.cum || []).forEach(function (p) { cum.push(p); });
  });
  cum.sort(function (a, b) { return a[0] < b[0] ? -1 : 1; });
  var pf = null, gw = 0, gl = 0;
  gs.forEach(function (g) { var a = g.all || {}; if (a.avgWin) gw += a.avgWin * Math.round((a.win || 0) * (a.n || 0) / 100);
    if (a.avgLoss) gl += -a.avgLoss * ((a.n || 0) - Math.round((a.win || 0) * (a.n || 0) / 100)); });
  if (gl > 0) pf = gw / gl;
  return {n: n, winRate: n ? Math.round(win / n * 100) : null, avg: n ? sum / n : null, pf: pf, cum: cum};
}
function kellyRows(P) {
  // 每核心策略凱利：f* = p - (1-p)/b，b=平均賺/平均賠（逐筆 pct 實測）；先觀察不改倉位
  var KIND2BUCKET = {"做多候選": "longs", "做空候選": "shorts", "竭盡缺口做空": "gapShorts"};
  var pcts = {};
  Object.keys(P.tradesByDay || {}).forEach(function (d) {
    (P.tradesByDay[d] || []).forEach(function (t) {
      var k = KIND2BUCKET[t.kind] || (t.kind.indexOf("隔日沖") === 0 ? "overnight" : "flow");
      (pcts[k] = pcts[k] || []).push(t.pct);
    });
  });
  return (P.buckets || []).filter(function (b) { return b.key !== "flow"; }).map(function (b) {
    var xs = pcts[b.key] || [], w = xs.filter(function (x) { return x > 0; }), l = xs.filter(function (x) { return x <= 0; });
    var p = xs.length ? w.length / xs.length : null;
    var aw = w.length ? w.reduce(function (a, x) { return a + x; }, 0) / w.length : null;
    var al = l.length ? Math.abs(l.reduce(function (a, x) { return a + x; }, 0) / l.length) : null;
    var f = (p != null && aw && al) ? p - (1 - p) / (aw / al) : null;
    return {label: b.label, capPct: b.capPct, n: xs.length, winRate: p == null ? null : Math.round(p * 100),
            payoff: (aw && al) ? aw / al : null, f: f};
  });
}
function kellyBox(P) {
  var rows = kellyRows(P);
  if (!rows.length) return null;
  var t = h("table", {class: "tbl"}, h("tr", {}, h("th", {}, "策略"), h("th", {}, "凱利 f*"),
    h("th", {}, "半／四分之一"), h("th", {}, "現行分倉上限")));
  rows.forEach(function (r) {
    var fTxt = r.f == null ? "—" : (r.f * 100).toFixed(1) + "%" + (r.f <= 0 ? "（不應下注）" : "");
    t.appendChild(h("tr", {},
      h("td", {}, r.label, h("div", {class: "tag"}, r.n + " 筆・勝率 " + (r.winRate == null ? "—" : r.winRate + "%") +
        "・盈虧比 " + (r.payoff == null ? "—" : f2(r.payoff)) + (r.n < 20 ? "・⚠️ 證據不足" : ""))),
      h("td", {class: r.f != null && r.f <= 0 ? "down" : ""}, fTxt),
      h("td", {}, r.f == null ? "—" : (r.f * 50).toFixed(1) + "%／" + (r.f * 25).toFixed(1) + "%"),
      h("td", {}, "≤" + r.capPct + "%")));
  });
  return h("div", {}, h("h4", {}, "🧮 凱利倉位（先觀察，不改倉位）"), h("div", {class: "wrap"}, t),
    h("p", {class: "note"}, "f*＝勝率 −（1−勝率）÷盈虧比，逐筆實測 pct 計算；凱利是理論上限，實務用半／四分之一。n<20 證據不足、f*≤0 不應下注。與現行分倉上限並列對照，未達自動門檻前不調整。"));
}
function compareChart(P) {
  // 績效比較圖：核心紙上權益% vs SMC 影子累積%
  var core = (P.curve || []).map(function (c) { return [c.date, (c.equity / P.capital - 1) * 100]; });
  var smc = smcStats();
  var series = [{label: "核心紙上權益", col: "#c81e23", pts: core}];
  if (smc.cum.length) series.push({label: "SMC影子累積", col: "#7048e8", pts: smc.cum});
  var W = 640, H = 190, pad = 34;
  var all = [0]; series.forEach(function (s) { s.pts.forEach(function (p) { all.push(p[1]); }); });
  var lo = Math.min.apply(null, all), hi = Math.max.apply(null, all);
  if (hi - lo < 1) { hi += 0.5; lo -= 0.5; }
  var dates = []; series.forEach(function (s) { s.pts.forEach(function (p) { if (dates.indexOf(p[0]) < 0) dates.push(p[0]); }); });
  dates.sort();
  var X = function (d) { return pad + (dates.length < 2 ? 0 : dates.indexOf(d) / (dates.length - 1)) * (W - pad * 2); };
  var Y = function (v) { return 12 + (hi - v) / (hi - lo) * (H - 44); };
  var svg = '<svg viewBox="0 0 ' + W + " " + H + '" style="width:100%;height:auto" role="img" aria-label="績效比較圖">' +
    '<line x1="' + pad + '" y1="' + Y(0) + '" x2="' + (W - pad) + '" y2="' + Y(0) + '" stroke="var(--line)" stroke-dasharray="4 3"/>' +
    series.map(function (s) {
      return s.pts.length > 1 ? '<polyline points="' + s.pts.map(function (p) { return X(p[0]).toFixed(1) + "," + Y(p[1]).toFixed(1); }).join(" ") +
        '" fill="none" stroke="' + s.col + '" stroke-width="2.5"/>' : "";
    }).join("") +
    '<text x="2" y="' + (Y(hi) + 5) + '" font-size="14" fill="var(--mute)">' + hi.toFixed(1) + '%</text>' +
    '<text x="2" y="' + (Y(lo) + 5) + '" font-size="14" fill="var(--mute)">' + lo.toFixed(1) + '%</text>' +
    (dates.length ? '<text x="' + pad + '" y="' + (H - 4) + '" font-size="14" fill="var(--mute)">' + md(dates[0]) + '</text>' +
      '<text x="' + (W - pad) + '" y="' + (H - 4) + '" font-size="14" fill="var(--mute)" text-anchor="end">' + md(dates[dates.length - 1]) + "</text>" : "") +
    "</svg>";
  var legend = series.map(function (s) {
    var last = s.pts.length ? s.pts[s.pts.length - 1][1] : null;
    return '<span style="color:' + s.col + '">━</span> ' + s.label + (last == null ? "（累積中）" : " " + (last > 0 ? "+" : "") + last.toFixed(2) + "%");
  }).join("　");
  var chart = h("div", {});
  chart.innerHTML = "<h4>📈 績效比較圖（核心 vs SMC 影子）</h4>" + svg +
    '<p class="note">' + legend + "。SMC 2026-12-25 起前向記錄、不推播不佔分倉，n=" + smc.n +
    "・勝率 " + (smc.winRate == null ? "—" : smc.winRate + "%") + "・PF " + (smc.pf == null ? "—" : f2(smc.pf)) +
    (smc.n < 20 ? "・⚠️ 證據不足" : "") + "，2027-01-08 兩週彙報只建議去留。</p>";
  return chart;
}
function corePerfTable() {
  // 各策略一表（2026-12-24 B 核心）：自動交易門檻 n>=20 且 PF>1.5，資料來自紙上模擬 byKind
  var P = MARKET.paper;
  if (!P || !(P.byKind || []).length) return null;
  var t = h("table", {class: "tbl"}, h("tr", {}, h("th", {}, "策略"), h("th", {}, "n/勝率"),
    h("th", {}, "平均/PF")));
  P.byKind.forEach(function (r) {
    t.appendChild(h("tr", {class: "clk", style: r.autoReady ? "" : "opacity:.75", title: "點看選股與進出場",
        onclick: function () { stratModal(r); }},
      h("td", {}, r.kind + " ›", h("div", {class: "tag"}, "maxDD " + r.maxDD + "%" +
        (r.kind.indexOf("隔日沖") === 0 ? "・只算買得到的" : "") +
        "・" + (r.autoReady ? "✅ 達標" : r.n < 20 ? "不到 20 筆" : "PF不足"))),
      h("td", {}, r.n + "・" + (r.winRate == null ? "—" : r.winRate + "%")),
      h("td", {}, h("span", {class: cls(r.avgPct)}, fp(r.avgPct)), h("div", {class: "tag"}, "PF " + (r.pf == null ? "—" : f2(r.pf))))));
  });
  return h("div", {}, h("div", {class: "wrap"}, t),
    h("button", {class: "btn wide", onclick: function () { goPicksSub("sh"); }}, "👻 影子對照、被擋下的單、凱利倉位 ›"),
    h("p", {class: "note"}, "新口徑：漲停/跌停成交率 50%、停損滑價、封頂 -3.2%、maxDD 逐筆。" +
      "自動交易門檻：單策略 n≥20 且 PF>1.5，未達標只通知不自動。"));
}

// ---------- 👻 影子計劃獨立頁（2026-12-25，使用者拍板） ----------
// 彙整全部影子：狀態/樣本/績效/升級門檻一頁看完；只顯示，不改選股/推播/計分。
// 升級原則：當沖類 n≥20 且 PF>1.5；波段類滿60交易日、事件去重≥30、超額單調為正；研究類累積20日再議。
function shadowPage() {
  var P = MARKET.paper || {}, sh = P.shadow || {}, S = MARKET.swing || {}, sp = S.perf || {};
  var box = h("div", {});
  box.appendChild(h("div", {class: "vts"}, vtag("👻 只記錄", "key"), vtag("不影響選股・推播・計分", "warn")));
  box.appendChild(tip("怎麼看、何時升級", h("div", {}, h("p", {}, "右上長條是樣本累積到門檻的進度。下面每列是勝率長條（虛線＝50%）、平均報酬和筆數，淡色＝不到 20 筆，先不要下結論。"),
    h("p", {}, "升級門檻：當沖類 20 筆以上且獲利因子（PF）> 1.5；波段類滿 60 交易日、事件 30 筆以上；研究類累積 20 日。滿了還要週檢討判讀才升級。")), "shhow"));
  var stat = function (x) {  // {n, avgPct/avg, winRate/win, pf}
    if (!x || !x.n) return "樣本不足（0 筆）";
    var avg = x.avgPct != null ? x.avgPct : x.avg, win = x.winRate != null ? x.winRate : x.win;
    return x.n + " 筆・勝率 " + (win == null ? "—" : win + "%") + "・平均 " + fp(avg) +
      (x.pf != null ? "・PF " + f2(x.pf) : "");
  };
  var eta = function (n, need) { return n >= need ? "✅ 樣本達門檻（" + n + "/" + need + "），待週檢討判讀" : "記錄中（" + n + "/" + need + "）"; };
  var rows = [];
  var add = function (grp, name, status, perf, gate) { rows.push([grp, name, status, perf, gate]); };
  // 當沖/隔日沖影子
  var sm = smcStats();
  add("當沖", "SMC 結構進場", eta(sm.n, 20), stat({n: sm.n, avgPct: sm.avg, winRate: sm.winRate, pf: sm.pf}), "n≥20・PF>1.5・2027-01-08 彙報");
  var kr = kellyRows(P), kn = kr.reduce(function (a, r) { return a + r.n; }, 0);
  add("當沖", "凱利倉位顯示", "顯示觀察中（合計 " + kn + " 筆）", kr.map(function (r) { return r.label + " " + r.n + "筆" + (r.f == null ? "" : " f*" + (r.f * 100).toFixed(0) + "%"); }).join("・") || "樣本不足", "顯示觀察，不改分倉");
  var tu = P.turtle || {}, tua = tu.a || {}, tub = tu.b || {};
  var tustat = function (x) { return x && x.n ? x.n + " 筆・勝率 " + x.winRate + "%・淨 " + (x.net >= 0 ? "+" : "") +
    x.net.toLocaleString() + "・PF " + (x.pf == null ? "—" : f2(x.pf)) + "・回撤 " + fp(x.maxDD) : "累積中"; };
  add("當沖", "海龜三件套（ATR sizing 配對）", eta(tu.pairN || 0, tu.pairMinN || 30),
    "A 現行分倉 " + tustat(tua) + "；B 海龜 1%÷2×ATR " + tustat(tub) +
    "（同事件配對，缺 ATR " + (tu.missingAtr || 0) + " 筆不進 B 帳不補值）。" +
    "族群曝險上限 " + (tu.sectorCapPct || 25) + "%（暫定）：超限 " + ((tu.sectorOver || {}).groups || 0) +
    " 組・未超 " + ((tu.sectorUnder || {}).groups || 0) + " 組・族群未知 " + (tu.sectorUnknown || 0) +
    " 筆，只標示不擋單。回撤降倉（只套 B 帳）：觸發 " + (tu.ddTriggers || 0) + " 次・降倉日 " +
    (tu.ddDays || 0) + " 日（回撤 ≥5% 縮 20%、≥10% 再縮 20%）。" + (tu.note || "") + "（1/2 新增）",
    "配對 n≥30 且 B 的 PF 與回撤同時不劣於 A 才建議套用；不改選股/推播/分倉");
  var op = P.optimize || {}, ono = op.overnight || {}, ops = op.pickShort || {}, oss = op.scanSegment || {}, odd = op.dedup || {};
  add("當沖", "優化配對（隔日沖降倉/封單濾網・選空嚴濾網）", eta((ono.a || {}).n || 0, op.pairMinN || 30),
    "隔日沖 A現行50% " + tustat(ono.a) + "；B降倉25% " + tustat(ono.b) + "；C封單品質≥" + (ono.sealMin == null ? "—" : ono.sealMin) + "（中位暫定）" + tustat(ono.c) +
    "。盤中選空 A現行 " + tustat(ops.a) + "；B嚴版（量比≥4・主動賣≥75%・跌1.5~3%，暫定）" + tustat(ops.b) + "，推播維持關閉。" +
    "掃描口徑分段：12/31前 " + ((oss.before || {}).perDay || 0) + " 則/日 vs 12/31起 " + ((oss.after || {}).perDay || 0) +
    " 則/日（背景錯開全覆蓋，PF分段看）；pick去重重複 " + ((oss.after || {}).pickDup || 0) + "。" +
    "影子去重：跌深好股 " + (odd.reboundN || 0) + "・九策略 " + (odd.stratN || 0) + "・重疊 " + (odd.overlapN || 0) +
    "（" + (odd.overlapRate == null ? "—" : odd.overlapRate + "%") + "）・去重後 " + (odd.dedupN || 0) + "。（1/2 新增）",
    "配對 n≥30 週檢討判讀才建議套用；不改選股/分倉/推播");
  add("當沖", "做多品質分層", eta((sh.qualityHigh || {}).n || 0, 20),
    "高 " + stat(sh.qualityHigh) + "；中 " + stat(sh.qualityMid) + "；低 " + stat(sh.qualityLow), "n≥20 再議排序加權");
  add("當沖", "投信加權排序", eta((sh.trustBuy || {}).n || 0, 20),
    "投信買 " + stat(sh.trustBuy) + "；無 " + stat(sh.trustNone) + "；昨漲停 " + stat(sh.prevLu), "n≥20 再議");
  add("當沖", "做多 rr 門檻對照", "rr≥1.2 已套用（12/28 起）",
    "rr<1.2 " + stat(sh.longLowRr) + "；rr≥1.2 " + stat(sh.longHighRr), "持續對照");
  add("當沖", "做空逆風", eta((sh.shortHeadwind || {}).n || 0, 20),
    "逆風 " + stat(sh.shortHeadwind) + "；順風 " + stat(sh.shortNormal), "n≥20 再議閘門");
  add("當沖", "盤中訊號時段閘門", "11:00 後不給曝險已套用", "晚盤 " + stat(sh.lateFlow), "持續對照");
  add("當沖", "被擋掉的候選照做", eta((P.secondEntry || {}).n || 0, 20), stat(P.secondEntry) + "。開盤不符或跳空太高沒做的候選，假設開盤照樣進場的結果（日 K 推估）；跟績效頁「被擋掉的候選若照做」同一批。", "n≥20・PF>1.5 才考慮放寬濾網；平均是負的代表擋得對");
  var L = P.ledger || {}, F = P.funnel;
  add("當沖", "影子帳本（截斷/風控擋）", "記錄中",
    "實際成交 " + stat(L.actual) + "；截斷 " + stat(L.truncated) + "；風控擋 " + stat(L.gated) + "。截斷和擋下的照原本進出場結算、不計權益，看被擠掉的是不是好交易；額度依風報比、量比、成交值排序。" +
    (F && F.total ? "做多候選 " + F.total + " 檔：觸發 " + F.triggered + "（" + F.triggerRate + "%）、跳空 " + F.gap + "、沒碰到 " + F.miss + "、開盤不符 " + F.openskip + "。" : ""), "只對照，不放寬風控");
  if (sh.onLocked) add("隔日沖", "買不到或無法確認的", "不計入績效", "買不到 " + stat(sh.onLocked) + "；無法確認 " + stat(sh.onUnknown) +
    "。收漲停或跌停、盤中 12:00 後沒有買得到的紀錄，或紀錄不足。這些實際上可能沒成交，算進績效會高估。", "只對照");
  add("隔日沖", "封板品質", eta((sh.sealHigh || {}).n || 0, 20),
    "高 " + stat(sh.sealHigh) + "；中 " + stat(sh.sealMid) + "；低 " + stat(sh.sealLow) +
    "；品質前5 " + stat(sh.sealTop5) + " vs 成交值前5 " + stat(sh.valTop5),
    "n≥20 再議排序");
  add("盤中欄位", "開盤 RVOL／周轉率／K棒品質／族群加分", "記錄中",
    "欄位已記錄顯示，績效分組累積中", "滿樣本再議加權");
  // 研究四項（無濾網取樣，只看方向）
  var rs = sh.research || {}, rd = rs.days || 0;
  var rstat = function (x) { return x && x.n ? x.n + " 筆・勝率 " + x.winRate + "%・平均 " + fp(x.avgPct) : "樣本不足"; };
  add("研究", "Day-type 行情分類", eta(rd, 20), "已分類 " + rd + " 日" +
    (rs.dayTypes ? "・最近 " + Object.keys(rs.dayTypes).sort().pop() + " " + rs.dayTypes[Object.keys(rs.dayTypes).sort().pop()] : ""), "累積 20 日再議");
  add("研究", "斐波回踩（5分BOS＋0.7–0.79區）", eta(rd, 20), rstat(rs.fibPullback) + "（無濾網取樣，12/26 新增）", "累積 20 日再議");
  var ep = rs.etfPassive || {};
  var epList = function (rows) {
    return (rows || []).map(function (r) {
      return r.code + " " + r.name + " " + (r.amt > 0 ? "+" : "") + r.amt + "億（佔成交值 " + r.ratio + "%）";
    }).join("、") || "無";
  };
  var epFwd = function (g) {
    return ["d1", "d5", "d20"].map(function (k) {
      var x = (g || {})[k];
      return k.replace("d", "") + "日 " + (x && x.n ? x.n + "筆・平均 " + fp(x.avgPct) : "累積中");
    }).join("・");
  };
  add("研究", "ETF 被動買賣盤推估", eta(ep.days || 0, 20),
    (ep.date ? ep.date + " 推估被動買盤：" + epList(ep.topBuy) + "；被動賣盤：" + epList(ep.topSell) + "。" : "") +
    "前向事件 " + (ep.events || 0) + " 筆（" + (ep.start || "2026-12-28") + " 起、同股同向 5 日去重）；買盤後 " + epFwd(ep.buy) +
    "；賣盤後 " + epFwd(ep.sell) + "（未扣成本）。以投信買賣超金額佔成交值≥15% 且≥3億推估 ETF 換股/申贖被動盤；" +
    "ETF 成分調整官方清單無穩定免費資料源、資料不足不補值（12/27 新增）",
    "累積 20 日且事件 n≥30 再議");
  add("研究", "盤中相對強弱 RS", eta(rd, 20),
    "RS強 " + rstat(rs.rsStrong) + "；RS弱 " + rstat(rs.rsWeak) + "（均值回歸方向）", "累積 20 日再議");
  var rbstat = function (x) { return x && x.n ? x.n + " 筆・勝率 " + x.winRate + "%・平均 " + fp(x.avgPct) +
    "・PF " + (x.pf == null ? "—" : f2(x.pf)) + "・賺賠比 " + (x.payoff == null ? "—" : f2(x.payoff)) +
    "・最大虧損 " + fp(x.maxLoss) : "累積中"; };
  var sq = rs.squeeze || {}, sqg = sq.groups || {};
  add("研究", "TTM Squeeze 波動壓縮突破 A/B/C", eta(sq.days || 0, 20),
    (sq.date ? sq.date + " 壓縮中 " + (sq.poolN || 0) + " 檔" +
      ((sq.pool || []).length ? "：" + sq.pool.map(function (r) {
        return r.code + " " + r.name + "（壓縮" + r.sqDays + "日・區間 " + r.zoneLo + "～" + r.zoneHi + "）";
      }).join("、") : "") + "。" : "") +
    "A壓縮釋放突破 " + rbstat(sqg.A) + "；B量增確認 " + rbstat(sqg.B) + "；C法人轉買 " + rbstat(sqg.C) +
    "；未結算 " + (sq.open || 0) + " 筆、買不到/停損太寬不計 " + (sq.miss || 0) + " 筆（" + (sq.start || "2026-12-30") +
    " 起前向、同股10日去重、扣成本0.571%+滑價0.1%）。" + (sq.note || "") + "（12/30 新增）",
    "前向20日・去重n≥30・PF>1.5 且 B/C 明顯優於 A 再議；不改選股/推播/分倉");
  var mc = sh.mcReplay || {}, mcev = mc.ev || {}, mcc = mc.calib || {};
  add("研究", "蒙地卡羅重播（歷史候選 bootstrap）", eta(mc.n || 0, 20),
    mc.n ? mc.from + "～" + mc.to + "・" + mc.days + " 日・進場 " + mc.n + " 筆（訊號統計口徑，非紙上資金）" +
      "；先碰目標 " + mc.targetPct + "%／先碰停損 " + mc.stopPct + "%／都沒碰 " + mc.neitherPct + "%" +
      "；平均 " + fp(mc.avgPct) + "；重播 10,000 次期望值中位 " + fp(mcev.median) +
      "（p5 " + fp(mcev.p5) + "～p95 " + fp(mcev.p95) + "，平均>0 機率 " + mcev.pPos + "%）" +
      (mc.cumR ? "；累計 R 中位 " + mc.cumR.median + "（p5 " + mc.cumR.p5 + "～p95 " + mc.cumR.p95 + "）" : "") +
      (mc.calib ? "；校準（判定 " + mcc.decisive + " 筆）：無漂移基準預測先碰目標 " + mcc.predPct +
        "% vs 實際 " + mcc.actualPct + "%（差 " + (mcc.gapPp > 0 ? "+" : "") + mcc.gapPp +
        "pp，實際 90% CI " + mcc.ciLo + "～" + mcc.ciHi + "%）" : "；校準樣本不足") +
      "。借 day-trader timemachine 重播概念、不接 broker；只記錄對照（12/28 新增）"
    : "樣本不足（0 筆），累積中",
    "進場 n≥20 且先碰判定≥20 再議；不改選股/計分/推播/分倉");
  // 波段影子
  var pp = sp.plans || {}, pn = Math.max((pp.d20 || {}).n || 0, (pp.d60 || {}).n || 0, (pp.d120 || {}).n || 0);
  add("波段", "短中長三列可進計畫", sp.plans ? eta(pn, 30) : "待首批（12/28 盤後）",
    sp.plans ? "20日 " + stat(pp.d20) + "；60日 " + stat(pp.d60) + "；120日 " + stat(pp.d120) : "樣本不足",
    "滿60日・事件≥30");
  var ee = sp.ema || {}, en = Math.max((ee.d5 || {}).n || 0, (ee.d10 || {}).n || 0, (ee.d20 || {}).n || 0);
  add("波段", "EMA 上穿（12/26・50/200）", sp.ema ? eta(en, 30) : "待首批（12/28 盤後）",
    sp.ema ? "5日 " + stat(ee.d5) + "；10日 " + stat(ee.d10) + "；20日 " + stat(ee.d20) : "樣本不足",
    "滿60日・事件≥30");
  add("波段", "法人價量方向分", sp.dir ? eta(sp.dirEvents || 0, 30) : "待首批（12/28 盤後）",
    sp.dir ? "已記錄 " + (sp.dirEvents || 0) + " 事件（去重）" +
      ["支撐", "中性", "出貨", "逆勢接"].map(function (k) {
        var x = (sp.dir.d20 || {})[k]; return "；" + k + " " + (x && x.n ? stat(x) : "累積中");
      }).join("") : "樣本不足",
    "滿60日・事件≥30・進計分上限15%");
  var mx = sp.maExit || {}, mxn = (mx.maExit || {}).n || 0;
  var mxstat = function (x) { return x && x.n ? x.n + " 筆・勝率 " + x.win + "%・平均 " + fp(x.avg) +
    "・PF " + (x.pf == null ? "—" : f2(x.pf)) + "・回吐 " + fp(x.giveback) + "・持有 " + x.hold + "日" : "累積中"; };
  add("波段", "均線出場對照（破5減半/破10全出 vs 移動停利）", eta(mxn, 20),
    "均線 " + mxstat(mx.maExit) + "；移停 " + mxstat(mx.trail) +
    "（短列可進配對完成才計，未完成 " + (mx.open || 0) + " 筆、事件 " + (mx.events || 0) + "，12/26 新增）",
    "配對 n≥20 比 PF 與回吐再議");
  add("波段", "ATR 移動出場 A/B（Chandelier 2.5/3.0×ATR22）", eta(mxn, 30),
    "現行移停 " + mxstat(mx.trail) + "；Ch2.5 " + mxstat(mx.ch25) + "；Ch3.0 " + mxstat(mx.ch30) +
    "（同一批短列可進事件配對、停損掛進場後最高價−k×ATR22只上移、鎖跌停順延不假設成交，未完成 " +
    (mx.open || 0) + " 筆、事件 " + (mx.events || 0) + "，12/30 新增）",
    "配對 n≥30 且 PF 與回吐同時優於現行移停再議；不改選股/推播/計分");
  // 每個計劃一張卡：進度條＋每組一列勝率條，原本的長文字收進「細節與門檻」（2026-12-31）
  var amtRows = function (list) { var mxA = Math.max.apply(null, [1].concat((ep.topBuy || []).concat(ep.topSell || []).map(function (r) { return Math.abs(r.amt); })));
    return h("div", {class: "dvs"}, (list || []).slice(0, 3).map(function (r) { return divRow(r.code + " " + r.name, r.amt, mxA, (r.amt > 0 ? "+" : "") + r.amt + " 億"); })); };
  var pool = function (list, f) { return list && list.length ? h("div", {class: "vts"}, list.slice(0, 6).map(f), list.length > 6 ? vtag("＋" + (list.length - 6) + " 檔") : null) : null; };
  var neg = vtag("沒有過濾的取樣，只看方向", "warn"), VIS = {
    "SMC 結構進場": [["全部", {n: sm.n, avgPct: sm.avg, winRate: sm.winRate}]],
    "凱利倉位顯示": kr.map(function (r) { return h("div", {}, divRow(r.label, r.f == null ? null : r.f * 100, 100, r.f == null ? null : "f* " + (r.f * 100).toFixed(0) + "%")); }).concat([h("div", {class: "tag"}, "f*＝理論下注比例，0 以下＝不該下注。都不到 20 筆的先不看。")]),
    "海龜三件套（ATR sizing 配對）": [["A 現行金額", tua], ["B 依波動調整", tub], h("div", {class: "vts"}, vtag("平均＝占整個帳戶", "nd"),
      vtag("族群超過上限 " + ((tu.sectorOver || {}).groups || 0) + " 組", (tu.sectorOver || {}).groups ? "warn" : ""), vtag("回撤減碼 " + (tu.ddTriggers || 0) + " 次"))],
    "優化配對（隔日沖降倉/封單濾網・選空嚴濾網）": [["隔日沖 現行", ono.a], ["隔日沖 少買一半", ono.b], ["隔日沖 封得牢", ono.c], ["選空 現行", ops.a], ["選空 更嚴", ops.b],
      h("div", {class: "vts"}, vtag("12/31 起掃描變多，前後不能直接比", "warn"), vtag("跌深好股和九策略重疊 " + (odd.overlapRate == null ? "—" : odd.overlapRate + "%")))],
    "做多品質分層": [["品質高", sh.qualityHigh], ["品質中", sh.qualityMid], ["品質低", sh.qualityLow]],
    "投信加權排序": [["投信買", sh.trustBuy], ["沒買", sh.trustNone], ["昨天漲停", sh.prevLu]],
    "做多 rr 門檻對照": [["風報 ≥1.2", sh.longHighRr], ["風報 <1.2", sh.longLowRr]],
    "做空逆風": [["逆風", sh.shortHeadwind], ["順風", sh.shortNormal]],
    "盤中訊號時段閘門": [["11 點後", sh.lateFlow]],
    "被擋掉的候選照做": [["全部", P.secondEntry]],
    "影子帳本（截斷/風控擋）": [["實際成交", L.actual], ["額度滿沒做", L.truncated], ["風控擋下", L.gated]],
    "買不到或無法確認的": [["買不到", sh.onLocked], ["無法確認", sh.onUnknown], vtag("⚠️ 可能沒成交，會高估", "warn")],
    "封板品質": [["品質高", sh.sealHigh], ["品質中", sh.sealMid], ["品質低", sh.sealLow], ["品質前 5", sh.sealTop5], ["成交前 5", sh.valTop5]],
    "斐波回踩（5分BOS＋0.7–0.79區）": [["全部", rs.fibPullback], neg],
    "盤中相對強弱 RS": [["比大盤強", rs.rsStrong], ["比大盤弱", rs.rsWeak], neg],
    "ETF 被動買賣盤推估": [h("div", {class: "tag"}, (ep.date ? md(ep.date) + " " : "") + "推估買賣超最多"), amtRows(ep.topBuy), amtRows(ep.topSell), ["買盤後隔天", (ep.buy || {}).d1], ["賣盤後隔天", (ep.sell || {}).d1], vtag("未扣成本", "warn")],
    "TTM Squeeze 波動壓縮突破 A/B/C": [["A 突破", sqg.A], ["B 加量", sqg.B], ["C 加法人", sqg.C], pool(sq.pool, function (r) { return vtag(r.code + " " + r.name + " " + r.sqDays + " 日"); })],
    "蒙地卡羅重播（歷史候選 bootstrap）": mc.n ? [outcomeBar(mc.targetPct, mc.stopPct, mc.neitherPct), h("div", {class: "vts"}, vtag("平均 " + fp(mc.avgPct), cls(mc.avgPct)), vtag("重播範圍 " + fp(mcev.p5) + "～" + fp(mcev.p95)))] : null,
    "短中長三列可進計畫": [["20 日", pp.d20], ["60 日", pp.d60], ["120 日", pp.d120]], "EMA 上穿（12/26・50/200）": [["5 日", ee.d5], ["10 日", ee.d10], ["20 日", ee.d20]],
    "法人價量方向分": ["支撐", "中性", "出貨", "逆勢接"].map(function (k) { return [k, ((sp.dir || {}).d20 || {})[k]]; }),
    "均線出場對照（破5減半/破10全出 vs 移動停利）": [["均線出場", mx.maExit], ["移動停利", mx.trail]], "ATR 移動出場 A/B（Chandelier 2.5/3.0×ATR22）": [["移動停利", mx.trail], ["ATR 2.5 倍", mx.ch25], ["ATR 3 倍", mx.ch30]]
  };
  var MORE = {"SMC 結構進場": function () { return compareChart(P); }, "凱利倉位顯示": function () { return kellyBox(P); }};   // 原本在績效頁的圖表
  // 每張卡一句話：在比什麼（2027-01-02 使用者「優化內容 補充」）
  var WHAT = {"SMC 結構進場": "突破前高後回到起漲區再買，會不會比較好", "凱利倉位顯示": "照勝率和賺賠比，理論上該下多少",
    "海龜三件套（ATR sizing 配對）": "波動大的買少一點，比現在的固定金額好嗎", "優化配對（隔日沖降倉/封單濾網・選空嚴濾網）": "隔日沖少買或只買封得牢的、選空條件拉高，會不會比較好",
    "做多品質分層": "量大、位置低的候選，是不是真的賺比較多", "投信加權排序": "投信有買的候選，要不要排前面", "做多 rr 門檻對照": "風報比 1.2 以上和以下差多少",
    "做空逆風": "大盤當天漲 1% 以上還做空，會不會比較差", "盤中訊號時段閘門": "11 點後才出現的訊號，不做對不對", "被擋掉的候選照做": "開盤不符、跳空太高沒做的，照做會怎樣",
    "影子帳本（截斷/風控擋）": "額度滿或風控沒做的單，後來賺還是賠", "買不到或無法確認的": "漲停買不到的隔日沖，另外列", "封板品質": "封得早、封得牢的漲停，隔天是不是比較好",
    "開盤 RVOL／周轉率／K棒品質／族群加分": "先把欄位記下來，之後再分組比較", "Day-type 行情分類": "把每天分成趨勢、震盪、分歧，看哪種盤適合哪種做法",
    "斐波回踩（5分BOS＋0.7–0.79區）": "5 分 K 突破後，拉回 0.7～0.79 再買", "ETF 被動買賣盤推估": "ETF 換股帶來的買賣，隔天會不會續走", "盤中相對強弱 RS": "11 點時比大盤強或弱的，到收盤怎麼走",
    "TTM Squeeze 波動壓縮突破 A/B/C": "盤整很久後突破，要不要再加量能、法人條件", "蒙地卡羅重播（歷史候選 bootstrap）": "把過去的交易重抽一萬次，看運氣占多少",
    "短中長三列可進計畫": "波段推薦寫「可進」之後，實際漲跌", "EMA 上穿（12/26・50/200）": "均線黃金交叉又有量，之後怎麼走", "法人價量方向分": "法人買賣加價量算出的方向，準不準",
    "均線出場對照（破5減半/破10全出 vs 移動停利）": "跌破 5 日、10 日線才賣，比移動停利好嗎", "ATR 移動出場 A/B（Chandelier 2.5/3.0×ATR22）": "停損跟著波動往上移，比現在的移動停利好嗎"};
  var cur = null, first = true, head1 = function () { var f = first; first = false; return f ? winHead() : null; };
  rows.forEach(function (r) {
    if (r[0] !== cur) { cur = r[0]; box.appendChild(h("h3", {}, cur)); }
    var pm = /(\d+)\/(\d+)）/.exec(r[2]), v = VIS[r[1]], isG = function (g) { return Array.isArray(g); };
    box.appendChild(h("div", {class: "card flat shc"},
      h("div", {class: "t"}, h("b", {}, r[1]), pm ? progBar(+pm[1], +pm[2]) : h("span", {class: "vt wrap", style: "flex:0 1 auto"}, r[2])),
      WHAT[r[1]] ? h("div", {class: "tag", style: "margin:2px 0 5px"}, WHAT[r[1]]) : null,
      v && v.some(isG) ? (v.some(function (g) { return isG(g) && g[1] && g[1].n; }) ? [head1(), v.map(function (g) { return isG(g) ? winRow(g[0], g[1], 20) : g; })] : [h("div", {class: "nd0", style: "margin:6px 0"}, "還沒有結果，累積中"), v.filter(function (g) { return !isG(g); })]) : v || null,
      tip("細節與門檻", [h("p", {}, r[2]), h("p", {}, r[3]), h("p", {}, h("b", {}, "門檻："), r[4]), MORE[r[1]] ? MORE[r[1]]() : null], "sh" + r[1])));
  });
  var SP = rs.stopped;   // 停止的紀錄收在最下面，數字停在當天（2026-12-31）
  if (SP) box.appendChild(foldBox("已停止", "⏹ 停止記錄的 " + SP.items.length + " 項", md(SP.date) + " 停止，舊數字保留", false, h("div", {}, winHead(), SP.items.map(function (x) {
    return h("div", {class: "card flat shc"}, h("div", {class: "t"}, h("b", {}, x.name), h("span", {class: "vt wrap", style: "flex:0 1 auto"}, md(x.from) + "～" + md(SP.date) + "・" + x.days + " 日")),
      x.groups.some(function (g) { return g[1].n; }) ? x.groups.map(function (g) { return winRow(g[0], g[1], 20); }) : h("div", {class: "nd0", style: "margin:6px 0"}, "沒有任何一筆成交，沒有績效"),
      h("p", {class: "note"}, x.note)); }))));
  box.appendChild(h("p", {class: "note"}, "原則：影子滿樣本、週檢討判讀才升級；不因短期好看提前套用。非投資建議。"));
  return box;
}
// 盤勢燈號、候選分級、新舊策略並排（2026-12-29；只顯示與記錄，不影響選股與通知，規則見 daytrade/dt/signal_watch.py）
var LIGHT_IC = {"做多": "🔴", "休息": "🟡", "做空": "🟢"};
// 盤前四項：只當大盤預估的參考，不另外給多空結論（2026-12-31 使用者拍板兩個判斷合成一個）
function lightTip(L) {
  var ic = function (p) { return p.s > 0 ? "▲ " : p.s < 0 ? "▼ " : "－ "; };
  return h("div", {}, h("div", {class: "tag", style: "margin-top:8px"}, "📎 台股自己的四項（參考，不計入上面的分數）"),
    h("div", {class: "vts"}, L.parts.map(function (p) { return vtag(ic(p) + p.k + " " + (p.k.indexOf("成交值") === 0 ? f2(p.v) + " 倍" : p.k.indexOf("家數") > 0 ? p.v + "%" : fp(p.v)), p.s > 0 ? "up" : p.s < 0 ? "down" : ""); })),
    tip("跟上面方向不同時看哪個", "以大盤預估為準：做多候選要不要取消是看它。它看美股、VIX、夜盤和波浪；這四項看台股 " + md(L.asof) + " 收盤的均線、漲跌家數和成交值，只當參考。準不準每天另外記錄，在「績效・檢討」最下面。", "light"));
}
function signalWatchBox() {
  var W = PERF && PERF.signalWatch; if (!W) return null;
  var box = h("div", {class: "rv"}), side = state.swSide || "short", mode = state.swMode || "hold", lt = state.swLight || "全部";
  var chips = function (list, cur, set) { return h("div", {class: "chips"}, list.map(function (v) {
    return h("button", {class: "chip btn" + (v[0] === cur ? " on" : ""), onclick: function () { set(v[0]); render(true); }}, v[1]); })); };
  var L = W.light, seen = L.groups.reduce(function (a, g) { return a + g.days; }, 0);
  box.appendChild(h("h4", {}, "盤前四項燈號準不準（只記錄）"));
  box.appendChild(seen ? h("div", {class: "wrap"}, h("table", {class: "tbl"}, h("tr", {}, h("th", {}, "燈號"), h("th", {}, "天數"), h("th", {}, "方向對"), h("th", {}, "大盤平均")),
    L.groups.map(function (g) { return h("tr", {}, h("td", {}, LIGHT_IC[g.label] + " " + g.label), h("td", {}, g.days), h("td", {}, g.hit == null || !g.days ? "—" : g.hit + "/" + g.days), h("td", {class: cls(g.avg)}, fp(g.avg))); })))
    : h("p", {class: "small"}, md(W.from) + " 起記錄，還沒有資料。"));
  var C = W[side];
  box.appendChild(h("h4", {}, "新舊策略並排"));
  box.appendChild(chips([["short", "做空"], ["long", "做多"]], side, function (v) { state.swSide = v; }));
  box.appendChild(chips([["hold", "抱到收盤"], ["plan", "照停損停利"]], mode, function (v) { state.swMode = v; }));
  box.appendChild(chips([["全部", "全部盤勢"], ["做多", "偏多日"], ["休息", "休息日"], ["做空", "偏空日"]], lt, function (v) { state.swLight = v; }));
  var line = function (g) {
    var a = lt === "全部" ? g[mode] : (g.byLight.filter(function (b) { return b.label === lt; })[0] || {})[mode] || {};
    return h("tr", {style: (a.trades || 0) < W.minTrades ? "opacity:.6" : ""}, h("td", {style: "text-align:left;white-space:normal"}, g.label), h("td", {}, a.trades || 0), h("td", {}, a.winRate == null ? "—" : a.winRate + "%"),
      h("td", {class: cls(a.avg)}, fp(a.avg)), h("td", {}, a.pf == null ? "—" : f2(a.pf)), h("td", {}, a.trades ? fp(a.maxDD) : "—"));
  };
  var head = function (t) { return h("tr", {}, [t, "筆數", "勝率", "期望值", "獲利因子", "最大回撤"].map(function (x) { return h("th", {}, x); })); };
  if (!C.n) box.appendChild(h("p", {class: "small"}, md(W.from) + " 起記錄，還沒有資料。"));
  else {
    box.appendChild(h("div", {class: "wrap"}, h("table", {class: "tbl"}, head("版本"), C.versions.map(line))));
    if (lt === "全部") [["byGrade", "分級"], ["byStage", "階段"], ["byInst", "法人"]].forEach(function (k) {
      if (C[k[0]].length) box.appendChild(h("div", {class: "wrap"}, h("table", {class: "tbl"}, head(k[1]), C[k[0]].map(line)))); });
  }
  box.appendChild(h("p", {class: "note"}, "同一批候選、同一套結算，都扣成本。每組滿 " + W.minTrades + " 筆才拿來比較，沒滿的用淡色。「抱到收盤」不受盤中先後推估影響，比選股好壞看這個；「照停損停利」用日線推估，數字偏樂觀。最大回撤是每筆報酬相加後的最大回落。"));
  return foldBox("並排", "盤勢燈號與新舊策略", seen ? "已記錄 " + seen + " 天" : md(W.from) + " 起累積，不影響選股", false, box);
}
function watchBox() {
  // 只記錄、不影響選股的觀察項目（2026-12-28 起累積）
  var P = PERF, box = h("div", {class: "rv"}), W = [P.gapStop, P.gapMktOpen, P.maDevWatch].filter(Boolean);
  if (!W.length) return null;
  var GS = P.gapStop;
  if (GS) box.appendChild(GS.checked ? h("details", {style: "margin:8px 0"}, h("summary", {style: "font-size:15px"}, "🧪 缺口做空停損試算（只記錄）"),
    h("div", {class: "wrap"}, h("table", {class: "tbl"}, h("tr", {}, h("th", {}, "做法"), h("th", {}, "勝率"), h("th", {}, "平均"), h("th", {}, "最差一筆")),
      GS.groups.map(function (g) { return h("tr", {}, h("td", {}, g.label), h("td", {}, g.winRate + "%"), h("td", {class: cls(g.avg)}, fp(g.avg)), h("td", {class: cls(g.worst)}, fp(g.worst))); }))),
    h("p", {class: "note"}, md(GS.from) + " 起 " + GS.traded + " 筆，其中 " + GS.checked + " 筆有足夠的 1 分 K 可以核對。漲到停損就用當時的取樣價回補，沒碰到就收盤回補。"))
    : h("p", {class: "small"}, "🧪 缺口做空停損試算：" + md(GS.from) + " 起記錄，還沒有核對得到的交易。"));
  var GM = P.gapMktOpen;
  if (GM) box.appendChild(GM.n ? h("details", {style: "margin:8px 0"}, h("summary", {style: "font-size:15px"}, "🧪 缺口做空看大盤開盤（只記錄）"),
    h("div", {class: "wrap"}, h("table", {class: "tbl"}, h("tr", {}, h("th", {}, "當天大盤"), h("th", {}, "筆數/天數"), h("th", {}, "勝率"), h("th", {}, "平均")),
      GM.groups.map(function (g) { return h("tr", {}, h("td", {}, g.label), h("td", {}, g.trades + "/" + g.days), h("td", {}, g.winRate == null ? "—" : g.winRate + "%"), h("td", {class: cls(g.avg)}, fp(g.avg))); }))),
    h("p", {class: "note"}, md(GM.from) + " 起 " + GM.n + " 筆。大盤開盤用全市場個股的開盤跳空依成交金額加權估計。每組滿 20 筆再看要不要改規則。"))
    : h("p", {class: "small"}, "🧪 缺口做空看大盤開盤：" + md(GM.from) + " 起記錄，還沒有交易。"));
  var MW = P.maDevWatch;
  if (MW) box.appendChild(MW.days ? h("details", {style: "margin:8px 0"}, h("summary", {style: "font-size:15px"}, "🧪 月線乖離觀察（只記錄）"),
    h("div", {class: "wrap"}, h("table", {class: "tbl"}, h("tr", {}, h("th", {}, "分組"), h("th", {}, "進場/候選"), h("th", {}, "照計畫平均"), h("th", {}, "開盤買收盤賣")),
      MW.groups.map(function (g) { return h("tr", {}, h("td", {}, g.label), h("td", {}, g.trades + "/" + g.n), h("td", {class: cls(g.avg)}, fp(g.avg)), h("td", {class: cls(g.openClose)}, fp(g.openClose))); }))),
    h("p", {class: "note"}, md(MW.from) + " 起 " + MW.days + " 個交易日。「開盤買收盤賣」算全部候選、未扣成本，不受盤中先後推估影響。"))
    : h("p", {class: "small"}, "🧪 月線乖離觀察：" + md(MW.from) + " 起記錄，還沒有資料。"));
  return foldBox("觀察", "只記錄的 " + W.length + " 項", md(W[0].from) + " 起累積，不影響選股", false, box);
}
function perfBox() {
  var box = h("div", {class: "rv"});
  var P = PERF;
  if (!P || !(P.picks || []).length) {
    box.appendChild(h("p", {class: "note"}, "收盤資料（約 18:30）進來後，會把每檔候選有沒有碰到進場、停損、目標價記在這裡，並累積勝率與盈虧比。"));
    return box;
  }
  box.appendChild(h("div", {class: "tag", style: "font-size:13px"}, md(P.from) + "～" + md(P.to) + "・" + P.days + " 個交易日・每檔 1 張、已扣手續費與當沖稅・更新 " + (P.updated || "").slice(5)));
  if ((P.pending || []).length) box.appendChild(h("p", {class: "note"}, P.pending.map(md).join("、") + " 的結果，等收盤資料（約 18:30）進來後自動補上。"));
  var win = state.pfWin || "all";
  var WL = [["all", "全部"], ["last20", "近 20 日"], ["last5", "近 5 日"]];
  box.appendChild(h("div", {class: "chips"}, WL.map(function (w) {
    return h("button", {class: "chip btn" + (w[0] === win ? " on" : ""), onclick: function () { state.pfWin = w[0]; render(true); }}, w[1]);
  })));
  var S = P.summary[win] || P.summary.all;
  var tiles = [["勝率", S.winRate == null ? "—" : S.winRate + "%", S.win + " 勝 / " + S.trades + " 筆"],
    ["盈虧比", f2(S.payoff), "平均賺 ÷ 平均賠"],
    ["平均每筆", fp(S.avg), "＝期望值", cls(S.avg)],
    ["獲利因子", f2(S.pf), "總賺 ÷ 總賠"],
    ["平均賺／平均賠", h("span", {}, h("span", {class: "up"}, fp(S.avgWin)), " ", h("span", {class: "down"}, fp(S.avgLoss))), ""],
    ["累積／最大回落", h("span", {}, h("span", {class: cls(S.sum)}, fp(S.sum)), " ", h("span", {class: "down"}, fp(S.maxDD))), "最長連敗 " + S.loseStreak + " 筆"]];
  box.appendChild(h("div", {class: "rvsum eqsum"}, tiles.map(function (x) {
    return h("div", {}, h("div", {class: "tag"}, x[0]), h("b", {class: x[3] || "", style: "font-size:18px"}, x[1]), x[2] ? h("div", {class: "tag"}, x[2]) : null);
  })));
  if (S.trades < 20) box.appendChild(h("p", {class: "note"}, "目前只有 " + S.trades + " 筆實際進場，勝率和盈虧比還會大幅變動，累積到 20 筆以上再下結論比較穩。"));
  var cv = pfCurve(P.daily); if (cv) box.appendChild(cv);
  var dt = h("table", {class: "tbl"}, h("tr", {}, h("th", {}, "日期"), h("th", {}, "進場/候選"), h("th", {}, "勝"), h("th", {}, "當日"), h("th", {}, "累積")),
    P.daily.slice().reverse().slice(0, 20).map(function (d) {
      return h("tr", {}, h("td", {}, md(d.date)), h("td", {}, d.trades + "/" + d.n), h("td", {}, d.trades ? String(d.win) : "—"),
        h("td", {class: cls(d.sum)}, d.trades ? fp(d.sum) : "—"), h("td", {class: cls(d.cum)}, fp(d.cum)));
    }));
  var daily = miniFold("每日結算", h("div", {class: "wrap"}, dt));
  var lim = state.pfAll ? 200 : 30;
  var pt = h("table", {class: "tbl picks rvt"}, h("tr", {}, h("th", {}, "股票"), h("th", {}, "結果／進→出"), h("th", {}, "報酬")),
    P.picks.slice(0, lim).map(function (r) {
      var t = r.touch || {}, mark = function (k, lab) { return lab + (t[k] ? "✓" : "✗"); };
      var wi = r.whatIf && r.whatIf.netPct != null ? "若照做 " + fp(r.whatIf.netPct) : "";
      var od = r.order && r.order.by === "1分K" && (r.order.first === "stop" || r.order.first === "target") ? "1分K " + r.order.t.slice(0, 2) + ":" + r.order.t.slice(2) + " 先碰" + (r.order.first === "stop" ? "停損" : "目標") : "";
      return h("tr", {onclick: function () { if (BY_CODE[r.code]) openDetail(r.code, "long"); }},
        h("td", {}, h("b", {}, r.code), " " + r.name, h("div", {class: "tag"}, md(r.date) + (r.rank ? "・第" + r.rank + "名" : "")),
          h("div", {class: "tag"}, mark("entry", "進") + " " + mark("target", "標") + " " + mark("stop", "損"))),
        h("td", {}, (PF_RES[r.result] || r.result) + (r.amb ? "＊" : "") + (r.minuteDiff ? " ⚠️" : ""),
          h("div", {class: "tag"}, pfNum(r.gapEntry ? r.tradeEntry : r.entry) + (r.exitPrice != null ? " → " + pfNum(r.exitPrice) : "")
            + "・損" + pfNum(r.stop) + "・標" + pfNum(r.target)),
          od ? h("div", {class: "tag"}, od) : null),
        h("td", {class: cls(r.netPct)}, r.netPct != null ? fp(r.netPct) : "—",
          h("div", {class: "tag"}, "高" + fp(r.mfe) + " 低" + fp(r.mae)), wi ? h("div", {class: "tag"}, wi) : null));
    }));
  box.appendChild(miniFold("逐筆紀錄（點股票看 K 線）", h("div", {}, h("div", {class: "wrap"}, pt),
    !state.pfAll && P.picks.length > lim ? h("button", {class: "chip btn", onclick: function () { state.pfAll = true; render(true); }}, "顯示全部 " + P.picks.length + " 筆") : null,
    h("p", {class: "note"}, "「進✓ 標✓ 損✗」是當天最高／最低有沒有碰到進場價、目標價、停損價（不管先後、也不管有沒有進場）；「高／低」是當天最高、最低離進場價幾 %。"))));
  box.appendChild(daily);
  var touchBox = h("div", {}), page = box;
  box = touchBox;
  var T = P.touch, R = P.results || {};
  box.appendChild(h("h4", {}, "全部 " + T.n + " 檔候選當天有沒有碰到"));
  box.appendChild(h("div", {class: "rvsum"}, [["進場價", T.entry], ["目標價", T.target], ["停損價", T.stop]].map(function (x) {
    return h("div", {}, h("div", {class: "tag"}, x[0]), h("b", {style: "font-size:18px"}, pfPct(x[1], T.n)), h("div", {class: "tag"}, x[1] + " 檔"));
  })));
  box.appendChild(h("p", {class: "small"}, "照計畫操作的結果：" + ["target", "stop", "breakeven", "trail", "close", "miss", "gap", "openskip", "nodata"].filter(function (k) { return R[k]; })
    .map(function (k) { return PF_RES[k] + " " + R[k]; }).join("・")));
  box = page;
  box.appendChild(miniFold("有沒有碰到進場、目標、停損", touchBox));
  var grp = h("div", {}), more = h("div", {}), grpAdd = function (e) { if (e) grp.appendChild(e); };
  if (P.exitCompare && P.exitCompare.old && P.exitCompare.old.trades) more.appendChild(h("p", {class: "small"},
    "🔀 離場雙軌：新（保本70%＋達標移動）平均 " + fp(P.exitCompare.new.avg) + "・PF " + f2(P.exitCompare.new.pf) +
    "；舊（固定停利）平均 " + fp(P.exitCompare.old.avg) + "・PF " + f2(P.exitCompare.old.pf) + "（" + P.exitCompare.old.trades + " 筆，20 筆後比較）"));
  grpAdd(pfGroupTable("依斐波位置（標記觀察）", P.byFib, "進場價在60日高低區間位置：低<0.382／中0.382~0.618／高>0.618。只觀察不計分。"));
  grpAdd(pfGroupTable("依MA20乖離（標記觀察）", P.byMaDev));
  grpAdd(pfGroupTable("依量比（標記觀察）", P.byVol));
  grpAdd(pfGroupTable("依風報比（標記觀察）", P.byRr, "做多 rr<1.2 已擋進場（2026-12-24 套用），分組為歷史對照。"));
  grpAdd(pfGroupTable("依排名", P.byRank));
  grpAdd(pfGroupTable("依標籤（一檔可能有多個標籤）", P.byTag));
  grpAdd(pfGroupTable("上市／上櫃", P.byMarket));
  grpAdd(pfGroupTable("被擋掉的候選若照做（濾網檢查）", P.whatIf, "開盤不符、跳空開高的候選，假設照樣做（開盤已過進場價就開盤進場，停損目標同距離平移）的結果；只做參考，不算進上面的績效。平均為負代表濾網擋得對。"));
  var G = P.gapShort;
  if (G && G.trades) more.appendChild(h("p", {class: "small"}, "🎯 竭盡缺口做空（另計）：" + G.trades + " 筆、勝率 " + G.winRate + "%、平均 " + fp(G.avg) + "、盈虧比 " + f2(G.payoff)));
  var SH = (P.short || {}).all;
  if (SH && SH.trades) more.appendChild(h("p", {class: "small"}, "🟩 做空候選（另計）：" + SH.trades + " 筆、勝率 " + SH.winRate + "%、平均 " + fp(SH.avg) + "、盈虧比 " + f2(SH.payoff)));
  [["long", "做多"], ["short", "做空"]].forEach(function (k) {
    var C = (P.minuteCheck || {})[k[0]];
    if (C && C.checked) more.appendChild(h("p", {class: "small"}, "🔎 " + k[1] + "用 1 分 K 核對（" + C.traded + " 筆進場中有 " + C.checked + " 筆核對得到）：平均 " +
      fp(C.minute.avg) + "，同一批用日 K 推估是 " + fp(C.daily.avg) + (C.flip ? "，賺賠相反 " + C.flip + " 筆" : "")));
  });
  var M = P.minute || {};
  more.appendChild(h("p", {class: "note"},
    "判斷規則：開盤不在開盤區間不做；開盤已到進場價視為跳空不追；盤中碰到進場價才進場，之後先碰停損停損；漲幅達目標距離70%停損移進場價（保本），達標後移動停損（自最高點回落目標距離50%出場），都沒碰到收盤出場（2026-12-23 起，舊口徑雙軌對照）。" +
    "同一天停損、目標都碰到（標＊）時，先後用日 K 推估：開盤靠近低點視為先低後高，反之先高後低。" +
    "有盤中 1 分 K 時另外核對實際先碰哪個" + (M.checked ? "（已核對 " + M.checked + " 筆，不一致 " + (M.diff || 0) + " 筆，標 ⚠️）" : "") + "，只標示、不改結果。日 K 推估的移動停利從當天最高點往回算，偏樂觀；1 分 K 核對照盤中通知的做法（到目標先出一半）。" +
    "勝負以扣成本後淨損益判斷。盈虧比＝平均賺 ÷ 平均賠；獲利因子＝總賺 ÷ 總賠。僅供檢討，不代表實際成交。"));
  box.appendChild(miniFold("依條件分組比較", grp));
  box.appendChild(miniFold("其他核對與計算規則", more));
  return box;
}

// ---------- 盤後檢討 ----------
var RV_LABEL = {target: ["✅", "停利"], stop: ["🛑", "停損"], both: ["🛑", "停損*"], breakeven: ["🔒", "保本出場"], trail: ["🎯", "移動停損"], close: ["⏹", "收盤出場"],
                miss: ["⏭", "未觸發"], gap: ["⤴", "跳空未追"], openskip: ["🚫", "開盤不符"], nodata: ["—", "無資料"]};
function money(v) { return (v > 0 ? "+" : "") + Math.round(v).toLocaleString(); }
function rvCls(v) { return v > 0 ? "up" : v < 0 ? "down" : ""; }
function reviewBox() {
  var box = h("div", {class: "rv"});
  var days = (REVIEW && REVIEW.days) || [];
  if (!days.length) {
    box.appendChild(h("p", {class: "note"}, "收盤快照（約 18:30）更新後，會把當天候選照計畫操作的結果與盈虧列在這裡。"));
    return box;
  }
  var sel = 0;
  try { sel = Math.min(+(sessionStorage.getItem("dt_rv_day") || 0), days.length - 1) || 0; } catch (e) {}
  var D = days[sel];
  box.appendChild(h("h4", {}, "檢討日 " + D.date.slice(5).replace("-", "/") + (D.date === (PICKS && PICKS.tradeDate) ? "（今天）" : ""),
    D.provisional ? h("span", {class: "badge warn"}, "暫定") : null));
  if (D.provisional) box.appendChild(h("p", {class: "note"}, "用盤中監控收盤時的即時開高低收先算；晚上收盤資料更新後會換成正式版本。"));
  if (days.length > 1) box.appendChild(h("div", {class: "chips daychips"}, days.slice(0, 10).map(function (d, i) {
    return h("button", {class: "chip btn" + (i === sel ? " on" : ""), onclick: function () {
      try { sessionStorage.setItem("dt_rv_day", i); } catch (e) {} render(true); }},
      d.date.slice(5).replace("-", "/"), h("span", {class: rvCls((((MARKET.paper || {}).curve || []).filter(function (c) { return c.date === d.date; })[0] || {}).net || 0)}, money((((MARKET.paper || {}).curve || []).filter(function (c) { return c.date === d.date; })[0] || {}).net || 0))); })));
  var _curve = (MARKET.paper || {}).curve || [];
  if (_curve.length) {
    var _cum = _curve.reduce(function (s, c) { return s + (c.net || 0); }, 0);
    var _recent = days.slice(0, 10).reduce(function (s, d) {
      var c = _curve.filter(function (x) { return x.date === d.date; })[0];
      return s + ((c && c.net) || 0); }, 0);
    box.appendChild(h("p", {class: "small"}, "累計損益（" + _curve[0].date.slice(5).replace("-", "/") + " 起）",
      h("b", {class: rvCls(_cum)}, " " + money(_cum) + " 元"),
      "・近 10 天合計 ", h("b", {class: rvCls(_recent)}, money(_recent) + " 元"),
      "（上方只顯示近 10 天）"));
  }
  var P = MARKET.paper;
  if (P) {
    box.appendChild(h("details", {class: "mf"}, h("summary", {}, "最近交易"),
      h("table", {class: "tbl picks rvt"}, h("tr", {}, h("th", {}, "日期"), h("th", {}, "股票"), h("th", {}, "訊號"), h("th", {}, "損益")),
        (P.recent || []).map(function (t) {
          return h("tr", {onclick: function () { openDetail(t.code); }},
            h("td", {}, t.date.slice(5)), h("td", {}, t.code + " " + t.name),
            h("td", {}, t.kind), h("td", {class: cls(t.net)}, (t.net > 0 ? "+" : "") + t.net.toLocaleString()));
        })),
      (P.notes || []).length ? tip("算法改過什麼（" + P.notes.length + " 次）", P.notes.slice().sort(function (a, b) { return a.date < b.date ? 1 : a.date > b.date ? -1 : 0; }).map(function (n) { return h("p", {}, h("b", {}, md(n.date)), "　" + n.text); }), "ppnotes") : null));
    if ((P.byRegime || []).length) box.appendChild(h("details", {class: "mf"},
      h("summary", {}, "分行情檢討（上漲／震盪／下跌）"),
      h("table", {class: "tbl picks"},
        h("tr", {}, h("th", {}, "行情"), h("th", {}, "筆數"), h("th", {}, "勝率"), h("th", {}, "淨損益"), h("th", {}, "PF")),
        P.byRegime.map(function (g) {
          return h("tr", {}, h("td", {}, g.label + (g.n < 10 ? "（樣本小）" : "")),
            h("td", {}, g.n), h("td", {}, g.winRate == null ? "—" : g.winRate + "%"),
            h("td", {class: rvCls(g.net)}, money(g.net)),
            h("td", {}, g.pf == null ? "—" : f2(g.pf)));
        })),
      h("p", {class: "note"}, "行情定義：交易當日加權指數漲跌 ≥+0.5% 上漲、≤-0.5% 下跌、其餘震盪（±0.5% 與盤中做空趨勢濾網同一標準，以下多屬雜訊）。隔日沖以進場日行情計。僅檢討顯示、不計分、不影響選股；筆數少時參考價值低。")));
  }
  var pc = ((MARKET.paper || {}).curve || []).filter(function (c) { return c.date === D.date; })[0];
  if (pc) box.appendChild(h("p", {class: "small"}, "🧪 模擬帳戶當日損益 ", h("b", {class: rvCls(pc.net)}, money(pc.net) + " 元"), "・權益 NT$" + pc.equity.toLocaleString()));
  var bd0 = ((MARKET.paper || {}).byDay || {})[D.date] || {};
  var totN = 0, totW = 0, totNet = 0;
  Object.keys(bd0).forEach(function (k) { totN += bd0[k].n; totW += bd0[k].win; totNet += bd0[k].net; });
  var tiles = [["交易筆數", totN], ["勝", totW], ["負", totN - totW],
    ["勝率", totN ? Math.round(totW / totN * 100) + "%" : "—"],
    ["當日損益", money(totNet) + " 元"]]
    .concat(Object.keys(bd0).map(function (k) { return [k, bd0[k].n + " 筆 " + money(bd0[k].net)]; }));
  var tileDetail = h("div", {});
  var showTrades = function (kind) {
    var rows = (((MARKET.paper || {}).tradesByDay || {})[D.date] || []).filter(function (t) { return !kind || t.kind === kind; });
    tileDetail.innerHTML = "";
    tileDetail.appendChild(h("h4", {}, (kind || "全部") + "・當日進出場個股 " + rows.length + " 筆"));
    if (!rows.length) tileDetail.appendChild(h("p", {class: "note"}, "這天沒有這類交易。"));
    else tileDetail.appendChild(h("div", {class: "wrap"}, h("table", {class: "tbl picks"},
      h("tr", {}, h("th", {}, "股票"), h("th", {}, "訊號"), h("th", {}, "進場→出場"), h("th", {}, "報酬"), h("th", {}, "損益")),
      rows.map(function (t) {
        return h("tr", {onclick: function () { openDetail(t.code); }},
          h("td", {}, h("b", {}, t.code), " " + t.name), h("td", {}, t.kind),
          h("td", {}, (t.entry == null ? "—" : f2(t.entry)) + " → " + (t.exit == null ? "收盤" : f2(t.exit)), h("div", {class: "tag"}, (t.whyIn || "") + (t.whyOut ? "・" + t.whyOut : ""))),
          h("td", {class: cls(t.pct)}, t.pct == null ? "—" : fp(t.pct)),
          h("td", {class: cls(t.net)}, money(t.net)));
      }))));
  };
  box.appendChild(h("div", {class: "rvsum"}, tiles.map(function (x, i) {
    return h("div", {style: "cursor:pointer", title: "點看當日進出場個股",
      onclick: function () { showTrades(i >= 5 ? x[0] : null); }},
      h("div", {class: "tag"}, x[0]), h("b", {}, String(x[1]))); })));
  box.appendChild(tileDetail);
  tileDetail.appendChild(h("p", {class: "note"}, "點上方格子看當日進出場明細。"));
  var sideLine = function (lab, sm) {
    return sm && sm.n ? h("span", {}, lab + " " + sm.trades + "/" + sm.n + " 筆、勝率 " + (sm.winRate == null ? "—" : sm.winRate + "%") + "、",
      h("b", {class: rvCls(sm.net)}, money(sm.net) + " 元")) : null;
  };
  if (D.mode === 3) {
    if (D.gapRefilled) box.appendChild(h("p", {class: "note"}, "這天的開盤跳空是事後依規則補算的（當天沒有推播）。"));
  } else box.appendChild(h("p", {class: "small"}, "合計＝做多＋做空。", sideLine("做多", D.sumLong), D.sumLong && D.sumLong.n && D.sumShort && D.sumShort.n ? "；" : "", sideLine("做空", D.sumShort)));
  if (D.shortsRefilled) box.appendChild(h("p", {class: "note"}, "這天的做空候選是事後依現行做空規則補算的（當天沒有推播），結果僅供參考。"));
  var tbl = function (rows, side, sm, title) {
    var t = h("table", {class: "tbl picks rvt"}, h("tr", {}, h("th", {}, "股票"),
      h("th", {}, "結果／" + (side === "short" ? "空進" : "進場") + "→出場"), h("th", {}, "淨損益")));
    var n = function (v) { return v == null ? "—" : String(+(+v).toFixed(2)); };
    rows.forEach(function (r) {
      var L = RV_LABEL[r.result] || ["", r.result], tr = r.net != null;
      t.appendChild(h("tr", {onclick: function () { if (BY_CODE[r.symbol]) openDetail(r.symbol, side); }},
        h("td", {}, h("b", {}, r.symbol), " " + r.name,
          h("div", {class: "tag"}, "開" + n(r.open) + " 高" + n(r.high) + " 低" + n(r.low) + " 收" + n(r.close))),
        h("td", {}, L[0] + " " + L[1] + (r.amb ? "*" : ""), h("div", {class: "tag"}, h("span", {class: "en"}, n(r.entry)), tr ? " → " + n(r.exit) : "")),
        h("td", {class: tr ? rvCls(r.net) : ""}, tr ? money(r.net) : "—",
          tr ? h("div", {class: "tag " + rvCls(r.pct)}, (r.pct > 0 ? "+" : "") + f2(r.pct) + "%") : null)));
    });
    return [h("h4", {}, (title || (side === "short" ? "做空" : "做多")) + "　淨 ", h("span", {class: rvCls(sm.net)}, money(sm.net) + " 元"),
      "　勝率 " + (sm.winRate == null ? "—" : sm.winRate + "%") + "（" + sm.win + "/" + sm.trades + "）"), h("div", {class: "wrap"}, t)];
  };
  if (D.mode === 3) {
    if (D.longs.length) tbl(D.longs, "long", D.sumLong, "做多候選").forEach(function (e) { box.appendChild(e); });
    else box.appendChild(h("p", {class: "note"}, "做多候選：這天沒有。"));
    if ((D.shorts || []).length && D.sumShort) tbl(D.shorts, "short", D.sumShort, "做空候選").forEach(function (e) { box.appendChild(e); });
    if ((D.gapShorts || []).length) tbl(D.gapShorts, "short", D.sumGapShort, D.gapMode === "exhaust" ? "🎯 竭盡缺口做空（跌回昨收放空、收盤買回）" : "🎯 跳空做空（開盤賣、收盤買回）").forEach(function (e) { box.appendChild(e); });
    else box.appendChild(h("p", {class: "note"}, D.gapMode === "exhaust"
      ? (D.gapPaused ? "🎯 竭盡缺口做空：這天大盤" + ((D.regime || {}).label || "多頭趨勢") + "，暫停不做。" : "🎯 竭盡缺口做空：這天沒有「昨漲停、開高 5%～9.5%、盤中跌回昨收」的股票。")
      : "🎯 跳空做空：這天沒有開盤漲 7%～9.5% 的股票。"));
  }
  if (!D.mode && D.longs.length) tbl(D.longs, "long", D.sumLong, null).forEach(function (e) { box.appendChild(e); });
  if (!D.mode && D.shorts.length) tbl(D.shorts, "short", D.sumShort, null).forEach(function (e) { box.appendChild(e); });
  if (D.longs.concat(D.shorts).some(function (r) { return r.amb; }))
    box.appendChild(h("p", {class: "note"}, "＊停損與目標同日都碰到，先後順序是日 K 推估的，結果僅供參考。"));
  if (days.length > 1) {
    var tot = 0, tr = 0, win = 0;
    days.forEach(function (d) { tot += d.sum.net; tr += d.sum.trades; win += d.sum.win; });
    box.appendChild(h("p", {}, "自第一天（" + days[days.length - 1].date + "）起 " + days.length + " 個交易日，候選每檔都買賣 1 張的累計：", h("b", {class: rvCls(tot)}, money(tot) + " 元"),
      "，共 " + tr + " 筆，勝率 " + (tr ? Math.round(win / tr * 100) + "%" : "—")));
  }
  var sb = sigRowsBox(D.date); if (sb) box.appendChild(miniFold("當日盤中訊號", sb));
  var c = REVIEW.cost || {};
  box.appendChild(miniFold("怎麼算的", h("p", {class: "note"}, "以當日開高低收模擬：開盤不在候選的開盤區間不做；開盤已高於進場價視為跳空不追；盤中碰到進場價才算進場。盤中先後用日 K 推估（開盤靠近低點視為先走低再走高，反之先高後低），先碰停損就停損、先碰目標就停利，都沒碰到以收盤價出場。" +
    "跳空單以開盤價進場、收盤價出場。" +
    "成本含手續費 " + ((c.fee_rate || 0.001425) * 100).toFixed(4) + "%×" + (c.fee_discount || 0.6) + " 折（買賣各一次）＋當沖證交稅 " + ((c.tax_rate || 0.0015) * 100).toFixed(2) + "%＋滑價來回 " + ((c.slippage_rate || 0.001) * 100).toFixed(1) + "%，做空另加借券費假設 " + ((c.borrow_rate || 0.0008) * 100).toFixed(2) + "%，每檔 1 張。僅供檢討，不代表實際成交。")));
  return box;
}

// ---------- 處置／注意 ----------
function renderDisp() {
  var box = h("section", {}), D = MARKET.disp;
  box.appendChild(h("h2", {class: "ptitle"}, "注意／處置"));
  if (!D) { box.appendChild(h("p", {class: "note"}, "還沒有處置／注意資料（等下一次 screen 執行後產生）。")); return box; }
  var sub = state.dispTab || "in";
  var lists = {in: D.active || [], upcoming: D.upcoming || [], risk: D.risk || [], noticed: D.noticed || [], exited: D.exited || []};
  var names = {in: "處置中", upcoming: "即將處置", risk: "再注意就處置", noticed: "最新注意", exited: "近期出關"};
  box.appendChild(h("div", {class: "vts"}, vtag("公告到 " + md(MARKET.dispDate)), vtag("⛔ 處置中幾乎不能當沖", "warn")));
  box.appendChild(tip("處置是什麼", "處置中的股票分盤撮合、大額需預收款券，當沖幾乎做不了；「再注意就處置」是交易所公布的名單，明天起可能進處置。資料是盤後公告。", "dispwhat"));
  box.appendChild(h("div", {class: "chips"}, Object.keys(names).map(function (k) {
    return h("button", {class: "chip btn" + (sub === k ? " on" : ""), onclick: function () { state.dispTab = k; render(); }}, names[k] + " " + lists[k].length); })));
  var rows = lists[sub];
  if (!rows.length) box.appendChild(h("p", {class: "note"}, "目前沒有。"));
  rows.forEach(function (r) {
    var s = BY_CODE[r.code], m = s && s.m;
    var line, mins = r.minutes ? vtag("⏱ " + r.minutes + " 分盤", r.minutes >= 20 ? "warn" : "") : null, second = r.level === 2 || r.second ? vtag("第二次", "warn") : null, why = r.reason ? tip("原因", r.reason, "dp" + sub + r.code) : null;
    var span = h("span", {class: "tag"}, md(r.start) + "～" + md(r.end));
    if (sub === "in") {   // 處置期走到哪裡：用日曆天算長條，剩餘天數用公告資料
      var a0 = Date.parse(r.start), b0 = Date.parse(r.end), t0 = Date.parse(MARKET.dispDate), done = b0 > a0 ? (t0 - a0) / (b0 - a0) * 100 : null;
      line = [h("div", {class: "vts"}, vtag("⛔ 剩 " + (r.daysLeft || "?") + " 個交易日", "key"), mins, second, why),
        done == null || isNaN(done) ? span : h("div", {class: "dr"}, h("span", {class: "tag"}, md(r.start)), h("span", {class: "pg", style: "flex:1"}, h("span", {}, h("i", {style: "width:" + pc1(done)}))), h("span", {class: "tag"}, md(r.end) + " 出關"))];
    } else if (sub === "upcoming") line = [h("div", {class: "vts"}, vtag("📅 " + md(r.start) + " 起處置", "warn"), mins, second, span, why)];
    else if (sub === "risk") line = [h("div", {class: "vts"}, vtag("⚠️ 最快 " + md(r.earliest) + " 起處置", "warn"), second), r.text ? tip("公告", r.text, "dprisk" + r.code) : null];
    else if (sub === "noticed") line = [h("div", {class: "vts"}, vtag("連續注意 " + r.cons + " 天", r.cons >= 2 ? "warn" : ""), vtag("近 10 日 " + r.c10 + " 次"), vtag("近 30 日 " + r.c30 + " 次"))];
    else line = [h("div", {class: "vts"}, vtag("✅ " + md(r.end) + " 出關", "key"), mins, span)];
    box.appendChild(h("div", {class: "card" + (s ? "" : " flat"), onclick: s ? function () { openDetail(r.code); } : null},
      h("div", {class: "row1"}, h("b", {}, r.code + " " + (r.name || (s && s.p.name) || "")), h("span", {class: "tag"}, s ? (s.p.sec || "") + " " + mktName(s.p.mkt) : mktName(r.mkt || ""))),
      m ? h("div", {class: "nums"}, h("span", {}, h("b", {class: cls(m.chg)}, f2(m.close)), " ", h("span", {class: cls(m.chg)}, fp(m.chg))),
        h("span", {class: "tag"}, "成交 " + f1yi(m.turnover)), m.turnoverRate != null ? h("span", {class: "tag"}, "週轉 " + fmt1(m.turnoverRate) + "%") : null) : null,
      h("div", {class: "sub"}, line)));
  });
  box.appendChild(tip("注意、處置門檻", "現行門檻（2026-12-18 新制）：6 日累積漲跌幅逾 35%（上市櫃統一）且與全體／同類平均差幅達 30 個百分點才列注意第 1 款；處置一般 5 個營業日、約每 2 分鐘撮合。注意次數只算最近一次處置結束後的注意公告；不是每一款注意都納入處置計算，實際以交易所公告為準。「6日近注意門檻」「當沖擁擠」「族群輪動」（族群成交值達前20日均量1.5倍＋龍頭漲停＋上漲家數六成）「三天未過高破五日線」為觀察標籤（2026-12-21 新增後兩者），先顯示不計分，兩週後檢討。", "disprule"));
  return box;
}

// ---------- 條件查詢 ----------
function defaultRule(k) {
  var f = FIELD_BY_KEY[k];
  if (f.t === "bool") return {k: k, val: true};
  if (f.t === "select") return {k: k, op: "=", val: k === "mkt" ? "TWSE" : (sectors()[0] || "")};
  return {k: k, op: ">=", val: 0, val2: 0};
}
function sectors() {
  var set = {};
  STOCKS.forEach(function (s) { if (s.p.sec) set[s.p.sec] = 1; });
  return Object.keys(set).sort();
}
function saveRules() { try { localStorage.setItem("dt_rules2", JSON.stringify(state.rules)); } catch (e) {} }

function groupedOptions(fields, cur, prefix) {
  return GROUPS.map(function (g) {
    var fs = fields.filter(function (f) { return f.g === g.g; });
    return fs.length ? h("optgroup", {label: g.name}, fs.map(function (f) {
      return h("option", {value: f.k, selected: f.k === cur}, (prefix || "") + f.label); })) : null;
  });
}
function asofText(g) {
  var a = MARKET.asof || {};
  var k = function (d) { return d ? "資料至 " + String(d).slice(5).replace("-", "/") : "尚無資料"; };
  if (g.src === "k") return "每交易日收盤後更新｜資料至 " + MARKET.dataDate.slice(5).replace("-", "/");
  if (g.g === "basic") return "股本每日、當沖名單每日更新｜當沖" + k(a.daytrade);
  if (g.g === "big") return g.note + "｜" + k(a.tdcc) + (a.tdcc && !a.tdccPrev ? "（週增減下週起才有）" : "");
  if (g.g === "chip") return "法人" + k(a.inst) + (a.instDays != null && a.instDays < 5 ? "（連續法人資料 " + a.instDays + " 天，近5日／連買天數會逐日補齊）" : "") + "｜資券" + k(a.margin);
  if (g.g === "disp") return MARKET.dispDate ? "每交易日盤後公告｜資料至 " + MARKET.dispDate.slice(5).replace("-", "/") + "（注意次數只算最近一次處置結束後）" : "尚無資料";
  if (g.g === "fund") return "估值" + k(a.val) + "｜營收 " + (a.revenue || "—") + "｜EPS " + (a.eps || "—");
  return "";
}
function renderPicker() {
  var box = h("div", {class: "picker", id: "pickerTop"});
  box.appendChild(h("div", {class: "pk-head"}, h("b", {}, "選股條件"), h("span", {class: "unit"}, "　已選 " + state.rules.length + " 項"),
    h("button", {class: "x", onclick: function () { state.picker = false; render(); }}, "✕")));
  GROUPS.forEach(function (g) {
    var fs = FIELDS.filter(function (f) { return f.g === g.g; });
    var used = state.rules.filter(function (r) { return FIELD_BY_KEY[r.k] && FIELD_BY_KEY[r.k].g === g.g; }).length;
    var d = h("details", {class: "grp"});
    if (state.open[g.g] || used) d.open = true;
    d.ontoggle = function () { state.open[g.g] = d.open; };
    d.appendChild(h("summary", {}, h("span", {class: "gname"}, g.name, used ? h("span", {class: "badge pick"}, "已選 " + used) : null),
      h("span", {class: "gsub"}, asofText(g))));
    d.appendChild(h("div", {class: "chips"}, fs.map(function (f) {
      var on = state.rules.some(function (r) { return r.k === f.k; });
      return h("button", {class: "chip btn" + (on ? " on" : ""), onclick: function () {  // 再點一次＝取消
        if (on) state.rules = state.rules.filter(function (r) { return r.k !== f.k; });
        else state.rules.push(defaultRule(f.k));
        state.open[g.g] = true; state.preset = null; saveRules(); render(); }}, f.label);
    })));
    // 這一類已選的條件：直接在這裡改數值／是否，結果即時更新
    state.rules.forEach(function (r, i) { if (FIELD_BY_KEY[r.k] && FIELD_BY_KEY[r.k].g === g.g) d.appendChild(ruleRow(r, i)); });
    box.appendChild(d);
  });
  box.appendChild(h("button", {class: "btn wide", onclick: function () { state.rules = []; saveRules(); render(); }}, "清空所有條件"));
  return box;
}

function ruleRow(r, idx) {
  var f = FIELD_BY_KEY[r.k];
  var row = h("div", {class: "rule"}, h("span", {class: "rl"}, f.label));
  var upd = function () { saveRules(); runQuery(); };
  if (f.t === "num") {
    var selO = h("select", {onchange: function () { r.op = selO.value; saveRules(); render(); }},
      [[">=", "大於等於"], ["<=", "小於等於"], ["between", "介於"]].map(function (o) { return h("option", {value: o[0], selected: o[0] === r.op}, o[1]); }));
    row.appendChild(selO);
    var deb = null, onNum = function (key) { return function (e) { r[key] = e.target.value; clearTimeout(deb); deb = setTimeout(upd, 300); }; };
    row.appendChild(h("input", {type: "number", step: "any", value: r.val, oninput: onNum("val")}));
    if (r.op === "between") row.appendChild(h("input", {type: "number", step: "any", value: r.val2, oninput: onNum("val2")}));
    if (f.u) row.appendChild(h("span", {class: "unit"}, f.u));
  } else if (f.t === "bool") {
    var selB = h("select", {onchange: function () { r.val = selB.value === "1"; upd(); }},
      h("option", {value: "1", selected: r.val === true}, "是"), h("option", {value: "0", selected: r.val !== true}, "否"));
    row.appendChild(selB);
  } else {
    var selE = h("select", {onchange: function () { r.op = selE.value; upd(); }},
      h("option", {value: "=", selected: r.op !== "!="}, "等於"), h("option", {value: "!=", selected: r.op === "!="}, "不等於"));
    var opts = f.k === "mkt" ? [["TWSE", "上市"], ["TPEX", "上櫃"]] : sectors().map(function (s) { return [s, s]; });
    var selV = h("select", {onchange: function () { r.val = selV.value; upd(); }},
      opts.map(function (o) { return h("option", {value: o[0], selected: o[0] === r.val}, o[1]); }));
    row.appendChild(selE); row.appendChild(selV);
  }
  row.appendChild(h("button", {class: "x", onclick: function () { state.rules.splice(idx, 1); saveRules(); render(); }}, "✕"));
  return row;
}

var resultBox = null;
function renderQuery() {
  var box = h("section", {});
  var pr = h("div", {class: "chips"});
  presets(critOf(), MARKET.short, MARKET.long).forEach(function (ps) {
    pr.appendChild(h("button", {class: "chip btn" + (state.preset === ps.name ? " on" : ""), onclick: function () {
      state.rules = ps.rules.map(function (r) { return Object.assign({}, r); }); state.preset = ps.name; state.picker = true; saveRules(); render();
      var el = document.getElementById("pickerTop");  // 選完跳到「選股條件」分類那邊執行
      if (el) el.scrollIntoView({behavior: "smooth", block: "start"});
    }}, ps.name));
  });
  box.appendChild(pr);
  box.appendChild(tip("說明", "「今日候選規則」會列出全部符合條件的股票；首頁的做多候選只取前 " + (MARKET.criteria.max_picks || 8) + " 檔（族群帶頭、營收成長的排前面），大盤偏空時可能全部取消。條件會記在這支手機上。", "qnote"));
  var numFields = FIELDS.filter(function (f) { return f.t === "num"; });
  var selS = h("select", {onchange: function () { state.sortKey = selS.value; runQuery(); }},
    groupedOptions(numFields, state.sortKey, "排序："));
  box.appendChild(h("div", {class: "bar"},
    h("button", {class: "btn" + (state.picker ? " on" : ""), onclick: function () { state.picker = !state.picker; render(); }}, state.picker ? "收起條件分類" : (state.rules.length ? "＋ 新增／修改條件（已選 " + state.rules.length + "）" : "＋ 新增條件")),
    state.rules.length ? h("button", {class: "btn", onclick: function () { state.rules = []; state.preset = null; saveRules(); render(); }}, "清除條件") : null));
  if (state.picker) box.appendChild(renderPicker());
  if (!state.rules.length && !state.picker) box.appendChild(h("p", {class: "note"}, "按「＋ 新增條件」選擇篩選條件，結果會依條件即時更新。"));
  box.appendChild(h("div", {class: "bar"},
    selS, h("button", {class: "btn", onclick: function () { state.sortDir *= -1; runQuery(); }}, state.sortDir < 0 ? "由大到小" : "由小到大")));
  resultBox = h("div", {});
  box.appendChild(resultBox);
  setTimeout(runQuery, 0);
  return box;
}

function runQuery() {
  if (!resultBox) return;
  var rows = STOCKS.filter(function (s) {
    return matchAll(s.m, state.rules);
  });
  var k = state.sortKey, d = state.sortDir;
  rows.sort(function (a, b) {
    var x = a.m[k], y = b.m[k];
    if (x == null && y == null) return 0;
    if (x == null) return 1;
    if (y == null) return -1;
    return (x - y) * d;
  });
  resultBox.innerHTML = "";
  resultBox.appendChild(h("p", {class: "note"}, "符合 " + rows.length + " 檔" + (rows.length > 100 ? "（顯示前 100 檔）" : "") + "；點一檔看 K 線圖。"));
  var sf = FIELD_BY_KEY[k];
  var head = h("tr", {}, h("th", {}, "股票"), h("th", {}, "收盤"), h("th", {}, "漲跌"), h("th", {}, "額(億)"), h("th", {}, "量比"), h("th", {}, "5日振幅"),
    ["close", "chg", "turnover", "volRatio", "amp5"].indexOf(k) < 0 && sf ? h("th", {}, sf.label.replace(/（.*）/, "").slice(0, 8)) : null);
  var tb = h("table", {class: "tbl"}, head);
  rows.slice(0, 100).forEach(function (s) {
    var m = s.m;
    tb.appendChild(h("tr", {onclick: function () { openDetail(s.p.code); }},
      h("td", {}, h("b", {}, s.p.code), " " + s.p.name, dispBadge(m) || (m.excluded ? h("span", {class: "badge"}, "處置/注意") : null)),
      h("td", {class: cls(m.chg)}, f2(m.close)), h("td", {class: cls(m.chg)}, fp(m.chg)),
      h("td", {}, f2(m.turnover)), h("td", {}, f2(m.volRatio)), h("td", {}, f2(m.amp5)),
      ["close", "chg", "turnover", "volRatio", "amp5"].indexOf(k) < 0 && sf ? h("td", {}, f2(m[k])) : null));
  });
  resultBox.appendChild(h("div", {class: "wrap"}, tb));
}

// ---------- K線圖 ----------
var overlay = null, CH = null;

// 個股網址：#s=2330 直接打開那一檔（主畫面小工具、分享連結用）；資料裡沒有的代號就停在首頁
function openFromHash() {
  var m = /^#s=([0-9A-Za-z]{4,6})$/.exec(location.hash || "");
  if (m && BY_CODE[m[1]]) openDetail(m[1]);
}
function clearStockHash() {
  if (/^#s=/.test(location.hash || "")) try { history.replaceState(null, "", state.tab === "picks" ? location.pathname : "#" + state.tab); } catch (e) {}
}

function openDetail(code, side) {
  var s = BY_CODE[code];
  if (!s) { if (!stocksLoaded) loadStocks().then(function () { if (BY_CODE[code]) openDetail(code, side); }); return; }
  addRecent(code);
  var pr = MARKET.price, sc = MARKET.short, D = MARKET.criteria.avg_days;
  var pl = plan(s.p, pr, D, MARKET.long), ps = planShort(s.p, sc, D);
  var pickL = PICK_BY_CODE[code], pickS = SHORT_BY_CODE[code];
  if (pickL) pl = {entry: pickL.entryPrice, stop: pickL.stopPrice, target: pickL.targetPrice, rr: pickL.riskReward, swing: pl.swing, ok: true};
  if (pickS) ps = {entry: pickS.entryPrice, stop: pickS.stopPrice, target: pickS.targetPrice, rr: pickS.riskReward, swing: ps.swing, ok: true};
  CH = {s: s, plans: {long: pl, short: ps}, picks: {long: pickL, short: pickS}, lv: levels(s.p), pv: pivots(s.p), N: Math.min(90, s.p.c.length), e: null, cross: null,
        show: {ma5: true, ma10: true, ma20: true, ma60: true, ma120: false, lv: true, plan: true, pv: false, auto: true}};
  setSide(side || (pickS && !pickL ? "short" : "long"));
}

function setSide(side) {
  CH.side = side; CH.plan = CH.plans[side]; CH.pick = CH.picks[side];
  buildOverlay();
}

function chip(label, on, fn) { return h("button", {class: "chip btn" + (on ? " on" : ""), onclick: fn}, label); }

function buildOverlay() {
  if (overlay) overlay.remove();
  var s = CH.s, p = s.p, m = s.m;
  overlay = h("div", {class: "overlay"});
  var top = h("div", {class: "top"},
    h("button", {class: "btn", onclick: function () { overlay.remove(); overlay = null; document.body.style.overflow = ""; clearStockHash(); if (state.tab === "search") render(); }}, "← 返回"),
    h("b", {}, p.code + " " + p.name), leaderBadge(p.code), h("span", {class: "tag"}, (p.sec || "") + " " + mktName(p.mkt)), lqSpan(p.code),
    CH.pick ? h("span", {class: "badge pick"}, (CH.side === "short" ? "今日做空候選 #" : "今日候選 #") + CH.pick.rank) : null,
    dispBadge(m), m.excluded ? h("span", {class: "badge"}, "排除名單：" + p.x.join("、")) : null,
    h("button", {class: "btn watch" + (isWatched(p.code) ? " on" : ""), onclick: function () { toggleWatch(p.code); try { if (window.Notification && Notification.permission === "default") Notification.requestPermission(); } catch (e) {} buildOverlay(); }},
      isWatched(p.code) ? "★ 已追蹤" : "☆ 追蹤"),
    h("button", {class: "btn", title: "官方分點進出（盤後16:00公布，需驗證碼）", onclick: function () {
      window.open(p.mkt === "TPEX" ? "https://www.tpex.org.tw/zh-tw/mainboard/trading/info/brokerBS.html"
                                   : "https://bsr.twse.com.tw/bshtm/", "_blank");
    }}, "🏦 分點"));
  overlay.appendChild(top);
  var bt = briefOf(m);
  if (bt.length) { overlay.appendChild(briefTags(bt)); }
  var tabs = h("div", {class: "chips compact", style: "gap:2px;margin:4px 0"});
  [30, 60, 90, 120].forEach(function (n) {
    if (n <= p.c.length || n === 30) tabs.appendChild(chip(n + "日", CH.N === Math.min(n, p.c.length), function () { CH.N = Math.min(n, p.c.length); CH.e = null; buildOverlay(); }));
  });
  overlay.appendChild(tabs);
  var markRow = h("div", {class: "chips compact", style: "gap:4px;margin:2px 0"});
  markRow.appendChild(chip("壓力/支撐", CH.show.lv, function () { CH.show.lv = !CH.show.lv; buildOverlay(); }));
  markRow.appendChild(chip("隔日樞紐", CH.show.pv, function () { CH.show.pv = !CH.show.pv; buildOverlay(); }));
  markRow.appendChild(chip("進出場", CH.show.plan, function () { CH.show.plan = !CH.show.plan; buildOverlay(); }));
  markRow.appendChild(chip("做多試算", CH.side === "long", function () { setSide("long"); }));
  markRow.appendChild(chip("做空試算", CH.side === "short", function () { setSide("short"); }));
  overlay.appendChild(markRow);
  var maLegend = h("div", {style: "font-size:11px;margin:2px 0;white-space:nowrap;overflow:hidden"});
  var lastI = p.c.length - 1;
  MA_PERIODS.forEach(function (n) {
    var v = p.ma[n] && p.ma[n][lastI];
    maLegend.appendChild(h("span", {style: "color:" + MA_COLORS[n] + ";margin-right:6px"}, "MA" + n + ":" + (v == null ? "—" : v.toFixed(v < 100 ? 2 : 1))));
  });
  overlay.appendChild(maLegend);
  overlay.appendChild(h("div", {class: "info", id: "info"}, " "));
  var cv = h("canvas", {id: "chart"});
  var cvWrap = h("div", {style: "position:relative"});
  cvWrap.appendChild(cv);
  var zcol = h("div", {style: "position:absolute;right:56px;bottom:20px;display:flex;flex-direction:row;gap:4px;z-index:3"});
  var zbtn = function (label, fn) { return h("button", {style: "width:30px;height:30px;border-radius:8px;border:1px solid var(--line);background:rgba(255,255,255,0.9);font-size:14px;line-height:1;cursor:pointer;padding:0", onclick: fn}, label); };
  zcol.appendChild(zbtn("＋", function () { zoomBy(0.75); }));
  zcol.appendChild(zbtn("－", function () { zoomBy(1.33); }));
  zcol.appendChild(h("button", {style: "width:30px;height:30px;border-radius:8px;border:1px solid var(--line);background:rgba(255,255,255,0.9);font-size:9px;line-height:1;cursor:pointer;padding:0", onclick: function () { CH.e = null; CH.N = Math.min(90, p.c.length); redrawChart(); }}, "重設"));
  cvWrap.appendChild(zcol);
  overlay.appendChild(cvWrap);
  var selBar = h("div", {style: "display:flex;flex-wrap:wrap;gap:2px 10px;padding:4px 2px;border-top:1px solid var(--line)"});
  var selTab = function (label, on, fn) {
    var b = h("button", {style: "background:none;border:none;font-size:13px;padding:3px 2px;color:" + (on ? "#f76707" : "#868e96") + ";font-weight:" + (on ? "700" : "400") + ";cursor:pointer", onclick: fn}, label);
    selBar.appendChild(b);
  };
  var maAll = MA_PERIODS.every(function (n) { return CH.show["ma" + n]; });
  selTab("MA", maAll, function () { var v = !maAll; MA_PERIODS.forEach(function (n) { CH.show["ma" + n] = v; }); buildOverlay(); });
  selTab("EMA", !!CH.show.ema, function () { CH.show.ema = !CH.show.ema; buildOverlay(); });
  selTab("BOLL", !!CH.show.bb, function () { CH.show.bb = !CH.show.bb; buildOverlay(); });
  selTab("趨勢線", !!CH.show.auto, function () { CH.show.auto = !CH.show.auto; buildOverlay(); });
  selTab("斐波", !!CH.show.fib, function () { CH.show.fib = !CH.show.fib; buildOverlay(); });
  selTab("SAR", !!CH.show.sar, function () { CH.show.sar = !CH.show.sar; buildOverlay(); });
  selBar.appendChild(h("span", {style: "color:var(--line)"}, "|"));
  OSC_DEFS.forEach(function (od) { selTab(od.name, !!(CH.show.osc && CH.show.osc[od.key]), function () { CH.show.osc = CH.show.osc || {}; CH.show.osc[od.key] = !CH.show.osc[od.key]; buildOverlay(); }); });
  selTab("清除", false, function () { CH.show.auto = false; CH.show.bb = false; CH.show.fib = false; CH.show.sar = false; CH.show.ema = false; CH.show.osc = {}; buildOverlay(); });
  overlay.appendChild(selBar);
  overlay.appendChild(detailTables());
  document.body.appendChild(overlay);
  document.body.style.overflow = "hidden";
  var pts = {}, g0 = null;
  var idxAt = function (clientX) {
    var r = cv.getBoundingClientRect(), n = chartEnd(), N = CH.N, bw = (r.width - 4 - 54) / N;
    return Math.max(n - N, Math.min(n - 1, n - N + Math.floor((clientX - r.left - 4) / bw)));
  };
  var count = function () { return Object.keys(pts).length; };
  var startGesture = function () {
    var ids = Object.keys(pts), r = cv.getBoundingClientRect();
    g0 = {N: CH.N, e: chartEnd(), bw: (r.width - 58) / CH.N, moved: false};
    if (ids.length === 1) g0.x = pts[ids[0]];
    else g0.d = Math.max(10, Math.abs(pts[ids[0]] - pts[ids[1]]));
  };
  cv.addEventListener("pointerdown", function (e) {
    pts[e.pointerId] = e.clientX;
    try { cv.setPointerCapture(e.pointerId); } catch (x) { /* ignore */ }
    startGesture();
    if (count() === 1) { CH.cross = idxAt(e.clientX); redrawChart(); }
  });
  cv.addEventListener("pointermove", function (e) {
    if (!(e.pointerId in pts)) { if (e.pointerType === "mouse") { CH.cross = idxAt(e.clientX); redrawChart(); } return; }
    pts[e.pointerId] = e.clientX;
    var ids = Object.keys(pts), len = p.c.length;
    if (ids.length >= 2 && g0 && g0.d) {
      var d = Math.max(10, Math.abs(pts[ids[0]] - pts[ids[1]]));
      CH.N = Math.max(15, Math.min(len, Math.round(g0.N * g0.d / d)));
      CH.e = Math.max(CH.N, Math.min(len, g0.e));
      CH.cross = Math.max(CH.e - CH.N, Math.min(CH.e - 1, CH.cross == null ? CH.e - 1 : CH.cross));
      redrawChart();
    } else if (g0 && g0.x != null) {
      var dx = e.clientX - g0.x;
      if (Math.abs(dx) > 8) g0.moved = true;
      if (g0.moved) {
        CH.e = Math.max(CH.N, Math.min(len, g0.e - Math.round(dx / g0.bw)));
        if (CH.e >= len) CH.e = null;
      }
      CH.cross = idxAt(e.clientX);
      redrawChart();
    }
  });
  var up = function (e) {
    delete pts[e.pointerId]; if (count()) startGesture(); else g0 = null; };
  cv.addEventListener("pointerup", up);
  cv.addEventListener("pointercancel", up);
  cv.addEventListener("wheel", function (e) { e.preventDefault(); zoomBy(e.deltaY > 0 ? 1.15 : 0.87); }, {passive: false});
  CH.cross = p.c.length - 1;
  requestAnimationFrame(redrawChart);
}


function drawUserLines(cv, S) {
  if (!S.geo) return;
  var p = S.s.p, geo = S.geo;
  var gx = function (k) { return geo.padL + (k - geo.s0 + 0.5) * geo.bw; };
  var gy = function (v) { return geo.padT + (geo.hi - v) / (geo.hi - geo.lo) * geo.priceH; };
  var g0 = cv.getContext("2d");
  g0.save();
  if (S.show.bb) {
    var bb = bollinger(p.c, 20, 2);
    [["up", "#f08c00", []], ["dn", "#f08c00", []], ["mid", "#868e96", [4, 3]]].forEach(function (cfg) {
      g0.strokeStyle = cfg[1]; g0.lineWidth = 1; g0.setLineDash(cfg[2]); g0.beginPath();
      var started = false;
      for (var i = geo.s0; i < geo.s0 + geo.N; i++) { var v = bb[cfg[0]][i]; if (v == null) continue; if (!started) { g0.moveTo(gx(i), gy(v)); started = true; } else g0.lineTo(gx(i), gy(v)); }
      g0.stroke(); g0.setLineDash([]);
    });
  }
  if (S.show.auto) {
    var at = autoTrend(p.c.slice(0, geo.s0 + geo.N));
    var drawFit = function (fit, pts, color) {
      if (!fit || !pts.length) return;
      g0.strokeStyle = color; g0.lineWidth = 1.8; g0.beginPath();
      g0.moveTo(gx(pts[0][0]), gy(fit.m * pts[0][0] + fit.b));
      g0.lineTo(gx(geo.s0 + geo.N - 1), gy(fit.m * (geo.s0 + geo.N - 1) + fit.b));
      g0.stroke();
    };
    drawFit(at.up, at.highs.slice(-3), "#e03131");
    drawFit(at.dn, at.lows.slice(-3), "#2b8a3e");
    if (at.triangle) {
      var lastI = geo.s0 + geo.N - 1, apexI = lastI + at.triangle.apexIn;
      var apexV = at.up.m * apexI + at.up.b;
      g0.setLineDash([4, 3]);
      g0.strokeStyle = "#e03131"; g0.beginPath(); g0.moveTo(gx(lastI), gy(at.up.m * lastI + at.up.b)); g0.lineTo(gx(apexI), gy(apexV)); g0.stroke();
      g0.strokeStyle = "#2b8a3e"; g0.beginPath(); g0.moveTo(gx(lastI), gy(at.dn.m * lastI + at.dn.b)); g0.lineTo(gx(apexI), gy(apexV)); g0.stroke();
      g0.strokeStyle = "#9775fa";
      g0.beginPath(); g0.moveTo(gx(apexI), gy(at.triangle.upTarget)); g0.lineTo(geo.W - 54, gy(at.triangle.upTarget)); g0.stroke();
      g0.beginPath(); g0.moveTo(gx(apexI), gy(at.triangle.dnTarget)); g0.lineTo(geo.W - 54, gy(at.triangle.dnTarget)); g0.stroke();
      g0.setLineDash([]);
      g0.fillStyle = "#9775fa"; g0.font = "bold 12px Inter,'PingFang TC','Microsoft JhengHei','Noto Sans TC',sans-serif"; g0.textAlign = "left";
      g0.fillText("三角收斂：約 " + at.triangle.apexIn + " 日後收斂，突破 " + at.triangle.upTarget + "／跌破 " + at.triangle.dnTarget, geo.padL + 4, geo.padT + 10);
    }
  }
  if (S.show.fib) {
    var seg = p.c.slice(geo.s0, geo.s0 + geo.N);
    var hiI = geo.s0 + seg.indexOf(Math.max.apply(null, seg)), loI = geo.s0 + seg.indexOf(Math.min.apply(null, seg));
    var hiV = p.c[hiI], loV = p.c[loI], upTrend = hiI > loI;
    [["0.382", "#f08c00"], ["0.500", "#2b8a3e"], ["0.618", "#0ca678"]].forEach(function (cfg) {
      var r = parseFloat(cfg[0]), v = upTrend ? hiV - (hiV - loV) * r : loV + (hiV - loV) * r;
      g0.strokeStyle = cfg[1]; g0.lineWidth = 1; g0.beginPath(); g0.moveTo(geo.padL, gy(v)); g0.lineTo(geo.W - 54, gy(v)); g0.stroke();
      g0.font = "11px Inter,'PingFang TC','Microsoft JhengHei','Noto Sans TC',sans-serif"; g0.textAlign = "left";
      var ftxt = cfg[0] + " " + v.toFixed(v < 100 ? 2 : 1), fw = g0.measureText(ftxt).width + 6;
      g0.fillStyle = "rgba(255,255,255,0.85)"; g0.fillRect(geo.padL + 2, gy(v) - 7, fw, 14);
      g0.fillStyle = cfg[1]; g0.fillText(ftxt, geo.padL + 5, gy(v) + 3);
    });
  }
  g0.restore();
}
function chartEnd() { var len = CH.s.p.c.length; return CH.e == null ? len : Math.min(CH.e, len); }

function zoomBy(f) {
  var len = CH.s.p.c.length, e = chartEnd();
  CH.N = Math.max(15, Math.min(len, Math.round(CH.N * f)));
  CH.e = Math.max(CH.N, Math.min(len, e));
  if (CH.e >= len) CH.e = null;
  redrawChart();
}

function redrawChart() {
  var cv = document.getElementById("chart");
  if (!cv || !CH) return;
  drawChart(cv, CH);

  drawUserLines(cv, CH);
  var p = CH.s.p, i = CH.cross == null ? chartEnd() - 1 : Math.max(0, Math.min(CH.cross, p.c.length - 1));
  var _pc = i > 0 ? p.c[i - 1] : p.c[i];
  var _cc = p.c[i] > _pc ? "#e03131" : p.c[i] < _pc ? "#2b8a3e" : "#868e96";
  document.getElementById("info").innerHTML = "<b style=\"color:#1971c2\">" + p.dates[i] + "</b>　開" + f2(p.o[i]) + " 高<span style=\"color:#e03131\">" + f2(p.h[i]) + "</span> 低<span style=\"color:#2b8a3e\">" + f2(p.l[i]) + "</span> 收<b style=\"color:" + _cc + "\">" + f2(p.c[i]) + "</b>　量" + fi(p.v[i]) + "張";
}

function css(name, d) {
  var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || d;
}


function emaArr(a, n) { var k = 2 / (n + 1), out = [], prev = null; for (var i = 0; i < a.length; i++) { prev = prev == null ? a[i] : a[i] * k + prev * (1 - k); out.push(prev); } return out; }
function rsiArr(c, n) { var out = new Array(c.length).fill(null), g = 0, l = 0; for (var i = 1; i < c.length; i++) { var d = c[i] - c[i - 1]; if (i <= n) { g += Math.max(d, 0); l += Math.max(-d, 0); if (i === n) { g /= n; l /= n; out[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); } } else { g = (g * (n - 1) + Math.max(d, 0)) / n; l = (l * (n - 1) + Math.max(-d, 0)) / n; out[i] = l === 0 ? 100 : 100 - 100 / (1 + g / l); } } return out; }
function kdArr(p, n) { var K = new Array(p.c.length).fill(null), D = new Array(p.c.length).fill(null), k = 50, d = 50; for (var i = 0; i < p.c.length; i++) { if (i < n - 1) continue; var hh = -Infinity, ll = Infinity; for (var j = i - n + 1; j <= i; j++) { hh = Math.max(hh, p.h[j]); ll = Math.min(ll, p.l[j]); } var rsv = hh === ll ? 50 : (p.c[i] - ll) / (hh - ll) * 100; k = k * 2 / 3 + rsv / 3; d = d * 2 / 3 + k / 3; K[i] = k; D[i] = d; } return {K: K, D: D}; }
function macdArr(c) { var e12 = emaArr(c, 12), e26 = emaArr(c, 26), dif = c.map(function (_, i) { return e12[i] - e26[i]; }), dea = emaArr(dif, 9), hist = dif.map(function (v, i) { return (v - dea[i]) * 2; }); return {dif: dif, dea: dea, hist: hist}; }
function cciArr(p, n) { var out = new Array(p.c.length).fill(null); for (var i = n - 1; i < p.c.length; i++) { var tp = [], s = 0, j; for (j = i - n + 1; j <= i; j++) { var v = (p.h[j] + p.l[j] + p.c[j]) / 3; tp.push(v); s += v; } var m = s / n, md = 0; tp.forEach(function (v) { md += Math.abs(v - m); }); md /= n; out[i] = md === 0 ? 0 : (tp[n - 1] - m) / (0.015 * md); } return out; }
function wrArr(p, n) { var out = new Array(p.c.length).fill(null); for (var i = n - 1; i < p.c.length; i++) { var hh = -Infinity, ll = Infinity; for (var j = i - n + 1; j <= i; j++) { hh = Math.max(hh, p.h[j]); ll = Math.min(ll, p.l[j]); } out[i] = hh === ll ? -50 : (hh - p.c[i]) / (hh - ll) * -100; } return out; }
function biasArr(c, n) { var out = new Array(c.length).fill(null); for (var i = n - 1; i < c.length; i++) { var s = 0; for (var j = i - n + 1; j <= i; j++) s += c[j]; var m = s / n; out[i] = (c[i] - m) / m * 100; } return out; }
function sarArr(p) { var out = new Array(p.c.length).fill(null); if (p.c.length < 3) return out; var up = p.c[1] >= p.c[0], sar = up ? p.l[0] : p.h[0], ep = up ? p.h[0] : p.l[0], af = 0.02; for (var i = 1; i < p.c.length; i++) { sar = sar + af * (ep - sar); if (up) { sar = Math.min(sar, p.l[i - 1], i > 1 ? p.l[i - 2] : p.l[i - 1]); if (p.l[i] < sar) { up = false; sar = ep; ep = p.l[i]; af = 0.02; } else if (p.h[i] > ep) { ep = p.h[i]; af = Math.min(af + 0.02, 0.2); } } else { sar = Math.max(sar, p.h[i - 1], i > 1 ? p.h[i - 2] : p.h[i - 1]); if (p.h[i] > sar) { up = true; sar = ep; ep = p.h[i]; af = 0.02; } else if (p.l[i] < ep) { ep = p.l[i]; af = Math.min(af + 0.02, 0.2); } } out[i] = sar; } return out; }
var OSC_DEFS = [
  {key: "rsi", name: "RSI", title: "RSI(14)", lines: function (p) { return [{v: rsiArr(p.c, 14), c: "#9775fa", t: "RSI14"}]; }, refs: [30, 70]},
  {key: "kd", name: "KDJ", title: "KDJ(9,3,3)", lines: function (p) { var kd = kdArr(p, 9); var J = kd.K.map(function (k, i) { return k == null ? null : 3 * k - 2 * kd.D[i]; }); return [{v: kd.K, c: "#f08c00", t: "K"}, {v: kd.D, c: "#1c7ed6", t: "D"}, {v: J, c: "#e64980", t: "J"}]; }, refs: [20, 50, 80]},
  {key: "macd", name: "MACD", title: "MACD(12,26,9)", lines: function (p) { var m = macdArr(p.c); return [{v: m.dif, c: "#1c7ed6", t: "DIF"}, {v: m.dea, c: "#f08c00", t: "DEA"}]; }, bars: function (p) { return macdArr(p.c).hist; }, refs: [0]},
  {key: "cci", name: "CCI", title: "CCI(20)", lines: function (p) { return [{v: cciArr(p, 20), c: "#0ca678", t: "CCI20"}]; }, refs: [-100, 100]},
  {key: "wr", name: "威廉", title: "W%R(14)", lines: function (p) { return [{v: wrArr(p, 14), c: "#e64980", t: "W%R14"}]; }, refs: [-80, -20]},
  {key: "bias", name: "乖離", title: "BIAS", lines: function (p) { return [{v: biasArr(p.c, 10), c: "#1c7ed6", t: "BIAS10"}, {v: biasArr(p.c, 20), c: "#f08c00", t: "BIAS20"}]; }, refs: [0]}
];
function drawChart(cv, S) {
  var oscActive = (typeof OSC_DEFS !== "undefined" && S.show) ? OSC_DEFS.filter(function (od) { return S.show.osc && S.show.osc[od.key]; }) : [];
  cv.style.height = (340 + oscActive.length * 62) + "px";
  var dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight;
  if (!W || !H) return;
  if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr); }
  var g = cv.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, W, H);
  var fg = css("--fg", "#222"), mute = css("--mute", "#888"), line = css("--grid", "#8884"), up = css("--up", "#e03131"), down = css("--down", "#2b8a3e");
  var p = S.s.p, nAll = p.c.length, N = Math.min(S.N, nAll), n = Math.min(S.e == null ? nAll : S.e, nAll), s0 = Math.max(0, n - N), i;
  N = n - s0;
  var padL = 4, padR = 54, padT = 8, padB = 18, gap = 6;
  var oscH = oscActive.length * 62;
  var plotW = W - padL - padR, volH = Math.round((H - padT - padB - oscH) * 0.2), priceH = H - padT - padB - oscH - volH - gap;
  var lo = Infinity, hi = -Infinity;
  for (i = s0; i < n; i++) { if (p.l[i] < lo) lo = p.l[i]; if (p.h[i] > hi) hi = p.h[i]; }
  var pl = S.show.plan && S.plan ? [S.plan.entry, S.plan.stop, S.plan.target] : [];
  pl.forEach(function (v) { if (v < lo) lo = v; if (v > hi) hi = v; });
  var pad = (hi - lo) * 0.015 || hi * 0.01; lo -= pad; hi += pad;
  var y = function (v) { return padT + (hi - v) / (hi - lo) * priceH; };
  var bw = plotW / N, x = function (k) { return padL + (k - s0 + 0.5) * bw; };
  S.geo = {s0: s0, N: N, lo: lo, hi: hi, padL: padL, padT: padT, priceH: priceH, bw: bw, W: W, H: H};
  g.font = "11px Inter,'PingFang TC','Microsoft JhengHei','Noto Sans TC',sans-serif"; g.textBaseline = "middle";
  // 格線與價格軸
  g.lineWidth = 1; g.strokeStyle = line; g.fillStyle = mute; g.textAlign = "left";
  var gridNums = [];
  for (i = 0; i <= 4; i++) {
    var v = lo + (hi - lo) * i / 4, yy = Math.round(y(v)) + 0.5;
    g.beginPath(); g.moveTo(padL, yy); g.lineTo(W - padR, yy); g.stroke();
    gridNums.push({v: v, yy: yy});
  }
  // 日期軸
  g.textAlign = "center";
  for (i = 0; i < 5; i++) {
    var k = s0 + Math.round((N - 1) * i / 4), d = p.dates[k] || "";
    g.fillText(d.slice(5), Math.min(Math.max(x(k), 24), W - padR - 20), H - padB / 2 + 2);
  }
  // 成交量
  var vmax = 1;
  for (i = s0; i < n; i++) if (p.v[i] > vmax) vmax = p.v[i];
  var vy0 = padT + priceH + gap + volH;
  for (i = s0; i < n; i++) {
    var upd = p.c[i] >= p.o[i];
    g.fillStyle = upd ? up : down; g.globalAlpha = 0.55;
    var vh = p.v[i] / vmax * volH;
    g.fillRect(x(i) - bw * 0.35, vy0 - vh, Math.max(1, bw * 0.7), vh);
  }
  g.globalAlpha = 1;
  // K線
  for (i = s0; i < n; i++) {
    var isUp = p.c[i] >= p.o[i], col = isUp ? up : down, cx = x(i);
    g.strokeStyle = col; g.fillStyle = col;
    g.beginPath(); g.moveTo(cx, y(p.h[i])); g.lineTo(cx, y(p.l[i])); g.stroke();
    var top = y(Math.max(p.o[i], p.c[i])), bot = y(Math.min(p.o[i], p.c[i]));
    g.fillRect(cx - Math.max(1, bw * 0.32), top, Math.max(2, bw * 0.64), Math.max(1, bot - top));
  }
  // 均線
  g.lineWidth = 1.4;
  MA_PERIODS.forEach(function (per) {
    if (!S.show["ma" + per]) return;
    g.strokeStyle = MA_COLORS[per]; g.beginPath();
    var started = false;
    for (var j = s0; j < n; j++) {
      var val = p.ma[per][j];
      if (val == null) continue;
      if (!started) { g.moveTo(x(j), y(val)); started = true; } else g.lineTo(x(j), y(val));
    }
    g.stroke();
  });
  // 水平線（壓力／支撐／進出場）
  var hline = function (val, color, label, dash) {
    if (val < lo || val > hi) return;
    var yy = Math.round(y(val)) + 0.5;
    g.save(); g.strokeStyle = color; g.lineWidth = 1.2; g.setLineDash(dash || []);
    g.beginPath(); g.moveTo(padL, yy); g.lineTo(W - padR, yy); g.stroke(); g.restore();
    labels.push({y: yy, color: color, txt: label + " " + val.toFixed(val < 100 ? 2 : 1)});
  };
  var labels = [];
  if (S.show.lv) {
    S.lv.res.forEach(function (l) { hline(l.price, "#c2255c", "壓", [5, 4]); });
    S.lv.sup.forEach(function (l) { hline(l.price, "#0b7285", "撐", [5, 4]); });
  }
  if (S.show.pv && S.pv) {
    hline(S.pv.R2, "#e8590c", "R2", [2, 3]); hline(S.pv.R1, "#e8590c", "R1", [2, 3]); hline(S.pv.P, "#868e96", "P", [2, 3]);
    hline(S.pv.S1, "#1098ad", "S1", [2, 3]); hline(S.pv.S2, "#1098ad", "S2", [2, 3]);
  }
  if (S.show.plan && S.plan) {
    hline(S.plan.target, "#e03131", "標"); hline(S.plan.entry, css("--en", "#1971c2"), "進"); hline(S.plan.stop, "#2b8a3e", "損");
  }
  // 右側標籤：由上往下排開，避免互相遮住
  labels.sort(function (a, b) { return a.y - b.y; });
  var minGap = 15, ly = -1e9;
  labels.forEach(function (l) { l.ly = Math.max(l.y, ly + minGap); ly = l.ly; });
  var over = ly - (padT + priceH);
  if (over > 0) { for (var q = labels.length - 1, lim = padT + priceH; q >= 0; q--) { if (labels[q].ly > lim) labels[q].ly = lim; lim = labels[q].ly - minGap; } }
  g.textAlign = "left";
  labels.forEach(function (l) {
    var tw = g.measureText(l.txt).width + 4;
    if (Math.abs(l.ly - l.y) > 1) { g.save(); g.strokeStyle = l.color; g.lineWidth = 1; g.beginPath(); g.moveTo(W - padR - 6, l.y); g.lineTo(W - padR + 1, l.ly); g.stroke(); g.restore(); }
    g.fillStyle = l.color; g.fillRect(W - padR + 1, l.ly - 7, Math.min(tw, padR - 1), 14);
    g.fillStyle = "#fff"; g.fillText(l.txt, W - padR + 3, l.ly);
  });
  g.fillStyle = mute; g.textAlign = "left";
  gridNums.forEach(function (gn) {
    if (labels.some(function (l) { return Math.abs(l.ly - gn.yy) < 14; })) return;
    g.fillText(gn.v.toFixed(gn.v < 100 ? 2 : 1), W - padR + 4, gn.yy);
  });
 if (S.show.ema) {
    [[12, "#f08c00"], [26, "#1c7ed6"]].forEach(function (cfg) {
      var ev = emaArr(p.c, cfg[0]);
      g.strokeStyle = cfg[1]; g.lineWidth = 1.2; g.beginPath(); var started = false;
      for (i = s0; i < n; i++) { if (!started) { g.moveTo(x(i), y(ev[i])); started = true; } else g.lineTo(x(i), y(ev[i])); }
      g.stroke();
    });
  }
  if (S.show.sar) {
    var sar = sarArr(p);
    g.fillStyle = "#9775fa";
    for (i = s0; i < n; i++) { if (sar[i] == null) continue; g.beginPath(); g.arc(x(i), y(sar[i]), 1.6, 0, 7); g.fill(); }
  }
  oscActive.forEach(function (od, pi) {
    var top = padT + priceH + gap + volH + 4 + pi * 62, ph = 54;
    var lines = od.lines(p), bars = od.bars ? od.bars(p) : null;
    var mn = Infinity, mx = -Infinity;
    lines.forEach(function (ln) { for (var i2 = s0; i2 < n; i2++) { var v = ln.v[i2]; if (v != null) { mn = Math.min(mn, v); mx = Math.max(mx, v); } } });
    if (bars) for (var i3 = s0; i3 < n; i3++) { mn = Math.min(mn, bars[i3]); mx = Math.max(mx, bars[i3]); }
    (od.refs || []).forEach(function (r) { mn = Math.min(mn, r); mx = Math.max(mx, r); });
    if (mx <= mn) { mx = mn + 1; }
    var oy = function (v) { return top + 14 + (mx - v) / (mx - mn) * (ph - 14); };
    g.strokeStyle = line; g.lineWidth = 1; g.beginPath(); g.moveTo(padL, top); g.lineTo(W - padR, top); g.stroke();
    (od.refs || []).forEach(function (r) { g.strokeStyle = "#868e96"; g.setLineDash([3, 3]); g.beginPath(); g.moveTo(padL, oy(r)); g.lineTo(W - padR, oy(r)); g.stroke(); g.setLineDash([]); });
    if (bars) for (var i4 = s0; i4 < n; i4++) { g.fillStyle = bars[i4] >= 0 ? up : down; g.globalAlpha = 0.6; g.fillRect(x(i4) - bw * 0.3, Math.min(oy(bars[i4]), oy(0)), Math.max(1, bw * 0.6), Math.abs(oy(bars[i4]) - oy(0))); }
    g.globalAlpha = 1;
    lines.forEach(function (ln) {
      g.strokeStyle = ln.c; g.lineWidth = 1.4; g.beginPath(); var started = false;
      for (var i5 = s0; i5 < n; i5++) { var v = ln.v[i5]; if (v == null) continue; if (!started) { g.moveTo(x(i5), oy(v)); started = true; } else g.lineTo(x(i5), oy(v)); }
      g.stroke();
    });
    g.fillStyle = "rgba(255,255,255,0.85)"; g.fillRect(padL + 2, top + 1, W - padR - padL - 4, 14);
    g.font = "bold 11px Inter,'PingFang TC','Microsoft JhengHei','Noto Sans TC',sans-serif"; g.textAlign = "left";
    var hx = padL + 4;
    g.fillStyle = fg; g.fillText(od.title || od.name, hx, top + 11); hx += g.measureText(od.title || od.name).width + 8;
    lines.forEach(function (ln) { var v = ln.v[n - 1]; var txt = ln.t + ":" + (v == null ? "—" : v.toFixed(1)); g.fillStyle = ln.c; g.fillText(txt, hx, top + 11); hx += g.measureText(txt).width + 8; });
    if (bars) { var bv = bars[n - 1]; g.fillStyle = "#e64980"; g.fillText("MACD:" + (bv == null ? "—" : bv.toFixed(1)), hx, top + 11); }
  });
  // 十字線
  if (S.cross != null && S.cross >= s0 && S.cross < n) {
    var cxl = Math.round(x(S.cross)) + 0.5;
    g.save(); g.strokeStyle = mute; g.setLineDash([3, 3]); g.beginPath(); g.moveTo(cxl, padT); g.lineTo(cxl, vy0); g.stroke(); g.restore();
  }
}
function detailTables() {
  var s = CH.s, m = s.m, p = s.p, pl = CH.plan, lv = CH.lv, pr = MARKET.price;
  var box = h("div", {class: "detail"});
  var kv = function (title, rows) {
    var t = h("table", {class: "kv"});
    rows.forEach(function (r) { t.appendChild(h("tr", {}, h("td", {}, r[0]), h("td", {class: r[2] || ""}, r[1]))); });
    return h("div", {class: "blk"}, h("h3", {}, title), t);
  };
  var dist = function (v) { return v == null ? "—" : fp((v / m.close - 1) * 100); };
  var isS = CH.side === "short", rrMin = isS ? MARKET.short.rr_min : pr.rr_min, pv = CH.pv;
  var dd = md(p.dates[p.dates.length - 1]), nl = nearestLevel(pl, pv, lv, isS);
  var nxt = (MARKET.dates && PICKS && PICKS.tradeDate && PICKS.tradeDate > p.dates[p.dates.length - 1]) ? md(PICKS.tradeDate) : "下一交易日";
  // 隔日關鍵價位（樞紐）：收盤後就重算
  var dsg = function (v) { return v == null ? null : sgp((v / m.close - 1) * 100); };
  if (pv) box.appendChild(h("div", {class: "blk"}, h("h3", {}, "明天的關鍵價位"), h("div", {class: "vts"}, vtag(nxt + " 用"), vtag(dd + " 收盤算")),
    priceScale({now: m.close, stop: null, lo: pv.P, hi: pv.P, label: "關鍵價位", marks: [{px: pv.S2, c: "down", t: "支撐 2"}, {px: pv.S1, c: "down", t: "支撐 1"}, {px: pv.R1, c: "up", t: "壓力 1"}, {px: pv.R2, c: "up", t: "壓力 2"}]}),
    pxCells([["支撐 2", f2(pv.S2), dsg(pv.S2), "down"], ["支撐 1", f2(pv.S1), dsg(pv.S1), "down"], ["多空", f2(pv.P), dsg(pv.P), "en"], ["壓力 1", f2(pv.R1), dsg(pv.R1), "up"], ["壓力 2", f2(pv.R2), dsg(pv.R2), "up"]])));
  var esg = function (v) { return pl.entry && v != null ? sgp((v / pl.entry - 1) * 100) : null; }, planBlk;
  box.appendChild(planBlk = kv((isS ? "做空" : "做多") + "進場條件", [
    [isS ? "參考目標（進場下方最近支撐）" : "參考目標（進場上方最近壓力）", nl ? f2(nl[1]) + "（" + nl[0] + "，距進場 " + fp((nl[1] / pl.entry - 1) * 100) + "）" : "—", isS ? "down" : "up"],
    ["量能倍數", f2(m.volRatio) + " 倍"], ["成交金額", f2(m.turnover) + " 億"], ["前5日平均振幅", f2(m.amp5) + " %"],
    ["外資 / 投信買賣超", (p.f == null ? "—" : fi(p.f)) + " / " + (p.i == null ? "—" : fi(p.i)) + " 張"]]));
  planBlk.insertBefore(h("div", {}, h("div", {class: "vts"}, CH.pick ? vtag("今日候選", "key") : vtag("不是候選，只是試算", "warn"), vtag("依 " + dd + " 收盤")),
    priceScale({now: m.close, stop: pl.stop, lo: pl.entry, hi: pl.entry, label: "進場條件", marks: [{px: pl.target, c: isS ? "down" : "up", t: "目標"}]}),
    pxCells([["🛑 停損", f2(pl.stop), esg(pl.stop), isS ? "up" : "down"], [isS ? "🎯 空進" : "🎯 進場", f2(pl.entry), isS ? "低點下一檔" : "高點上一檔", "en"], ["🏁 目標", f2(pl.target), esg(pl.target), isS ? "down" : "up"],
      ["⚖️ 風報", f2(pl.rr), pl.rr != null && pl.rr >= rrMin ? "✅ 達標" : "⚠️ 未達 " + rrMin]])), planBlk.children[1]);
  var e = p.e || {}, nz = function (v, u, fn) { return v == null ? "—" : (fn || f2)(v) + (u || ""); };
  var dtTxt = e.dt == null ? "—" : !e.dt ? "否" : e.dts ? "可（暫停先賣後買）" : "可";
  box.appendChild(kv("籌碼與基本面", [
    ["股本 / 可現股當沖", nz(e.cap, " 億") + " / " + dtTxt],
    ["千張大戶持股（週增減）", nz(e.big, "%") + "（" + nz(e.bigChg, " 百分點") + "）", cls(e.bigChg)],
    ["股東人數（週增減）", nz(e.holders, " 人", fi) + "（" + nz(e.holdersChg, "%") + "）"],
    ["外資 / 投信 近5日", nz(e.f5, " 張", fi) + " / " + nz(e.i5, " 張", fi)],
    ["外資 / 投信 連買賣", nz(e.fDays, " 天", fi) + " / " + nz(e.iDays, " 天", fi)],
    ["融資餘額（增減）", nz(e.mg, " 張", fi) + "（" + nz(e.mgChg, "", fi) + "）", cls(e.mgChg)],
    ["融券餘額（增減）／券資比", nz(e.ss, " 張", fi) + "（" + nz(e.ssChg, "", fi) + "）／" + nz(e.msr, "%")],
    ["MACD DIF / 訊號 / 柱", nz(m.macdDif) + " / " + nz(m.macdDea) + " / " + nz(m.macdOsc), cls(m.macdOsc)],
    ["KD（K / D）/ RSI14", nz(m.k9) + " / " + nz(m.d9) + " / " + nz(m.rsi14)],
    ["本益比 / 淨值比 / 殖利率", nz(e.pe) + " / " + nz(e.pb) + " / " + nz(e.dy, "%")],
    ["今年累計 EPS", nz(e.eps, " 元") + ((MARKET.asof || {}).eps ? "（到 " + MARKET.asof.eps + "）" : "")],
    ["月營收（年增 / 月增）", nz(e.rev, " 億") + "（" + nz(e.revYoY, "%") + " / " + nz(e.revMoM, "%") + "）", cls(e.revYoY)]]));
  if (CH.pick) box.appendChild(h("p", {class: "note"}, CH.pick.reason + (CH.pick.tags && CH.pick.tags.length ? "　［" + CH.pick.tags.join("、") + "］" : "")));
  var resRows = lv.res.length ? lv.res.map(function (l) { return ["壓力 " + l.price.toFixed(2), "距現價 " + fp((l.price / m.close - 1) * 100) + "　（碰觸 " + l.n + " 次）", "up"]; }) : [["壓力", "近60日無更高的轉折高點"]];
  var supRows = lv.sup.length ? lv.sup.map(function (l) { return ["支撐 " + l.price.toFixed(2), "距現價 " + fp((l.price / m.close - 1) * 100) + "　（碰觸 " + l.n + " 次）", "down"]; }) : [["支撐", "近60日無更低的轉折低點"]];
  box.appendChild(kv("壓力位與支撐點", resRows.concat(supRows).concat([
    ["20日高 / 低", f2(m.high20) + " / " + f2(m.low20)], ["60日高 / 低", f2(m.high60) + " / " + f2(m.low60)]])));
  box.appendChild(kv("均線", [["收盤", f2(m.close) + "（" + fp(m.chg) + "）", cls(m.chg)]].concat(MA_PERIODS.map(function (n) {
    return ["MA" + n, f2(m["ma" + n]) + "　" + (m["ma" + n] == null ? "" : "收盤相對 " + fp((m.close / m["ma" + n] - 1) * 100))]; }))
    .concat([["多頭排列（5>10>20>60）", m.bull == null ? "資料不足" : m.bull ? "是" : "否"]])));
  if (isS) box.appendChild(tip("做空價位怎麼算", "做空：進場＝昨低下方一檔（先賣後買）；停損＝昨高上方一檔（落在進場價 +" + Math.round((MARKET.short.high_stop_band[0] - 1) * 100) + "%～+" + Math.round((MARKET.short.high_stop_band[1] - 1) * 100) +
    "% 內才採用），否則進場價 +" + (MARKET.short.stop_pct * 100) + "%；目標＝前波低點，限制在進場價 -" + (MARKET.short.target_min_pct * 100) + "%～-" + (MARKET.short.target_max_pct * 100) + "%。請先確認該檔可現股當沖先賣後買（平盤以下限制、融券／借券），這裡沒有檢查。", "dtshort"));
  var og = (MARKET.long || {}).open_gap;
  box.appendChild(tip("價位怎麼算", (pr.stop_amp ? "進場＝昨高上方一檔；停損＝進場價 − " + pr.stop_amp + " × 前5日平均振幅；目標＝進場價 + " + pr.target_amp + " × 前5日平均振幅（不超過漲停）" +
    (og ? "；開盤價需在昨收 " + (og[0] >= 0 ? "+" : "") + og[0] + "%～+" + og[1] + "% 之間才做，開太高或開低都不進場" : "") :
    "進場＝昨高上方一檔；停損＝昨低下方一檔（落在進場價 -" + Math.round((1 - pr.low_stop_band[1]) * 100) + "%～-" + Math.round((1 - pr.low_stop_band[0]) * 100) +
    "% 內才採用），否則進場價 -" + (pr.stop_pct * 100) + "%；目標＝前波高點，限制在進場價 +" + (pr.target_min_pct * 100) + "%～+" + (pr.target_max_pct * 100) + "%") +
    "。壓力／支撐＝近60日轉折高低點（左右各3根K線）合併 1.2% 內的價位。隔日樞紐用最新一日高低收計算（P＝(高+低+收)/3，R1＝2P−低，S1＝2P−高，R2／S2＝P±(高−低)），每天收盤資料進來後自動重算。僅依公開資料與固定規則計算，不是投資建議，未使用今日試撮價。", "dtplan"));
  return box;
}

init();
})(typeof window !== "undefined" ? window : globalThis);
