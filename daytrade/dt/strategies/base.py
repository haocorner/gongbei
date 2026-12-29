"""共用訊號格式與進出場規則（九策略同一套，才能互相比較）。

訊號：第 T 日收盤後產生 → T+1 開盤進場。
  {"date", "code", "name", "sec", "strategy", "kind", "close", "entryMax", "stop", "target", "level", "regime", "facts"}
  val20 是 20 日均成交值（元）。另有 score／grade／full／parts：策略評分（score.py），只供顯示與記錄。
  價格都是訊號當天的原始價；level 是該策略的失效參考價（只顯示，不參與統一出場）。
統一出場（2026-12-29 定，回測前固定）：停損＝收盤 − 2×ATR14（限制在 4%～10%）、目標＝收盤 + 2 倍停損距離、
  最多抱 20 個交易日；T+1 開盤高於收盤 3%（entryMax）、開盤就漲停、或開盤已跌破停損 → 不進場。
"""
from . import score
from .rules import FUNCS, PICKERS, Ctx, atr

ENTRY_GAP = 0.03
STOP_ATR, STOP_MIN, STOP_MAX, TARGET_R, MAX_HOLD = 2.0, 0.04, 0.10, 2.0, 20


def plan(b, t):
    """統一進出場價（還原價）。"""
    c = b.c[t]
    d = min(STOP_MAX, max(STOP_MIN, STOP_ATR * (atr(b, t) or c * 0.03) / c))
    return {"entryMax": c * (1 + ENTRY_GAP), "stop": c * (1 - d), "target": c * (1 + TARGET_R * d)}


def make_signal(p, code, t, strategy, hit):
    b = p.bars[code]
    k, px = b.k[t], plan(b, t)
    raw = lambda x: round(x / k, 2)
    return {"date": p.dates[t], "code": code, "name": b.name, "sec": p.sectors.get(code, ""), "strategy": strategy, "kind": hit["kind"],
            "close": raw(b.c[t]), **{x: raw(v) for x, v in px.items()}, "level": raw(hit["level"]) if hit.get("level") else None,
            "regime": p.regime(t), "facts": hit.get("facts") or {}, "val20": round(sum(b.val[t - 19:t + 1]) / 20)}


def scan(p, t, fund=None, only=None, errors=None):
    """第 t 天各策略的訊號。單一策略出錯只影響自己（記在 errors）。"""
    ctx, out = Ctx(p, t, fund, only), []
    for s in PICKERS:
        if only is not None and s not in only:
            continue
        try:
            for c in p.pool(t):
                hit = FUNCS[s](p, c, t, ctx)
                if hit:
                    sig = make_signal(p, c, t, s, hit)
                    try:                       # 評分壞掉不能弄丟訊號
                        sig.update(score.rate(p, c, t, s, ctx))
                    except Exception as ex:  # noqa: BLE001
                        if errors is None:
                            raise
                        errors.append(f"{s} {c} 評分: {ex!r}"[:200])
                    out.append(sig)
        except Exception as ex:  # noqa: BLE001  影子策略不能互相拖累
            if errors is None:
                raise
            errors.append(f"{s}: {ex!r}"[:200])
    return out
