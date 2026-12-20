# Solicitud de prueba manual M5/M15: mantener filtro de estructura direccional.
# Diseño aprobado: cartel de tendencia elevado, BOS/CHoCH con trazado estructural.
# -*- coding: utf-8 -*-
"""Parfan BTC Trend Analyzer — BTC-USDT / M5, M15, H1.
Analisis informativo. Solo velas cerradas. No ejecuta operaciones.
Envía tres imágenes verticales 3:4 (una por temporalidad) a Telegram.
"""
import json
import os
import random
import time
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle, FancyBboxPatch
from matplotlib.ticker import FuncFormatter

BASE_URL = "https://open-api.bingx.com"
KLINES_PATH = "/openApi/swap/v3/quote/klines"
SYMBOL = "BTC-USDT"
TIMEFRAMES = {"5m": 300_000, "15m": 900_000, "1h": 3_600_000}
STATE_FILE = "btc_trend_state.json"
CHART_FILES = {tf: f"parfan_btc_{tf}.png" for tf in TIMEFRAMES}
EMA_FAST, EMA_SLOW = 20, 50
RSI_PERIOD, ADX_PERIOD = 14, 14
ADX_MIN = 18.0
SLOPE_MIN_PERCENT = 0.08
PIVOT_LEFT, PIVOT_RIGHT = 3, 3
CHART_CANDLES = 100
TIMEOUT = 25
LOCAL_TZ = timezone(timedelta(hours=-3))


def bingx_get(url):
    last_error = "error desconocido"
    for attempt in range(4):
        req = urllib.request.Request(url, headers={"User-Agent": "ParfanBTCTrendAnalyzer/2.0"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if payload.get("code") != 0:
                raise RuntimeError(f"BingX {payload.get('code')}: {payload.get('msg', 'Error')}")
            return payload.get("data", [])
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}: {exc.reason}"
            if exc.code not in (418, 429) and exc.code < 500:
                raise RuntimeError(last_error) from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = str(exc)
        if attempt < 3:
            time.sleep(2 ** (attempt + 1))
    raise RuntimeError(f"No se pudo consultar BingX: {last_error}")


def get_candles(interval, interval_ms, limit=250):
    query = urllib.parse.urlencode({"symbol": SYMBOL, "interval": interval, "limit": limit})
    rows = bingx_get(f"{BASE_URL}{KLINES_PATH}?{query}")
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    by_time = {}
    for row in rows:
        if isinstance(row, dict):
            ts = int(row.get("time", row.get("openTime", 0)))
            candle = {"time": ts, "open": float(row["open"]), "high": float(row["high"]),
                      "low": float(row["low"]), "close": float(row["close"]),
                      "volume": float(row.get("volume", 0) or 0)}
            close_time = ts + interval_ms
        else:
            ts = int(row[0])
            candle = {"time": ts, "open": float(row[1]), "high": float(row[2]),
                      "low": float(row[3]), "close": float(row[4]),
                      "volume": float(row[5]) if len(row) > 5 else 0.0}
            close_time = int(row[6]) + 1 if len(row) > 6 else ts + interval_ms
        if close_time <= now_ms:
            by_time[ts] = candle
    data = [by_time[t] for t in sorted(by_time)]
    if len(data) < 100:
        raise RuntimeError(f"Velas cerradas insuficientes en {interval}: {len(data)}")
    return data


def ema(values, period):
    if len(values) < period:
        raise ValueError("Datos insuficientes para EMA")
    alpha = 2.0 / (period + 1.0)
    out = [sum(values[:period]) / period]
    for value in values[period:]:
        out.append(alpha * value + (1.0 - alpha) * out[-1])
    return out


def adx(candles, period=ADX_PERIOD):
    tr, plus_dm, minus_dm = [], [], []
    for i in range(1, len(candles)):
        cur, prev = candles[i], candles[i - 1]
        up, down = cur["high"] - prev["high"], prev["low"] - cur["low"]
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        tr.append(max(cur["high"] - cur["low"], abs(cur["high"] - prev["close"]),
                      abs(cur["low"] - prev["close"])))

    def smooth(values):
        current = sum(values[:period])
        result = [current]
        for value in values[period:]:
            current = current - current / period + value
            result.append(current)
        return result

    tr_s, plus_s, minus_s = smooth(tr), smooth(plus_dm), smooth(minus_dm)
    dx = []
    for t, p, m in zip(tr_s, plus_s, minus_s):
        pdi, mdi = (100 * p / t if t else 0), (100 * m / t if t else 0)
        dx.append(100 * abs(pdi - mdi) / (pdi + mdi) if pdi + mdi else 0)
    current = sum(dx[:period]) / period
    for value in dx[period:]:
        current = (current * (period - 1) + value) / period
    return current


def find_pivots(data):
    highs, lows = [], []
    for i in range(PIVOT_LEFT, len(data) - PIVOT_RIGHT):
        h, lo = data[i]["high"], data[i]["low"]
        if all(h > data[j]["high"] for j in range(i-PIVOT_LEFT, i+PIVOT_RIGHT+1) if j != i):
            highs.append((i, h))
        if all(lo < data[j]["low"] for j in range(i-PIVOT_LEFT, i+PIVOT_RIGHT+1) if j != i):
            lows.append((i, lo))
    return highs, lows


def structure_analysis(data):
    """Detecta rupturas con pivotes confirmados y conserva BOS/CHoCH recientes.

    El nivel de la linea BOS NO es el nivel roto: es el precio del pivot opuesto
    que inicia el impulso que termina rompiendo estructura. La linea nace en esa
    vela de origen y se prolonga hasta el borde derecho del grafico.
    """
    highs, lows = find_pivots(data)
    active_high = active_low = None
    used_highs, used_lows = set(), set()
    bias = "NEUTRAL"
    last_bos = None
    last_choch = None

    high_map = {i: p for i, p in highs}
    low_map = {i: p for i, p in lows}

    for i, candle in enumerate(data):
        confirmed_index = i - PIVOT_RIGHT
        if confirmed_index in high_map:
            active_high = (confirmed_index, high_map[confirmed_index])
        if confirmed_index in low_map:
            active_low = (confirmed_index, low_map[confirmed_index])

        close = candle["close"]
        broke_high = active_high and active_high[0] not in used_highs and close > active_high[1]
        broke_low = active_low and active_low[0] not in used_lows and close < active_low[1]

        # Si una vela excepcional rompe ambos extremos, se evita inventar direccion.
        if broke_high and broke_low:
            used_highs.add(active_high[0]); used_lows.add(active_low[0])
            continue

        if broke_high:
            pivot_i, broken_level = active_high
            origin = max((p for p in lows if p[0] < i), key=lambda x: x[0], default=None)
            event_type = "CHoCH" if bias == "BEARISH" else "BOS"
            event = {"type": event_type, "direction": "ALCISTA", "broken_level": broken_level,
                     "origin_index": origin[0] if origin else max(0, i-1),
                     "origin_price": origin[1] if origin else data[max(0, i-1)]["low"],
                     "pivot_index": pivot_i, "break_index": i, "time": candle["time"]}
            if event_type == "CHoCH":
                last_choch = event
                # Conserva el ultimo BOS: su linea marca el origen del impulso
                # cuyo quiebre posterior permite identificar un cambio estructural.
            else:
                last_bos = event
            bias = "BULLISH"
            used_highs.add(pivot_i)

        elif broke_low:
            pivot_i, broken_level = active_low
            origin = max((p for p in highs if p[0] < i), key=lambda x: x[0], default=None)
            event_type = "CHoCH" if bias == "BULLISH" else "BOS"
            event = {"type": event_type, "direction": "BAJISTA", "broken_level": broken_level,
                     "origin_index": origin[0] if origin else max(0, i-1),
                     "origin_price": origin[1] if origin else data[max(0, i-1)]["high"],
                     "pivot_index": pivot_i, "break_index": i, "time": candle["time"]}
            if event_type == "CHoCH":
                last_choch = event
                # Conserva el ultimo BOS: su linea marca el origen del impulso
                # cuyo quiebre posterior permite identificar un cambio estructural.
            else:
                last_bos = event
            bias = "BEARISH"
            used_lows.add(pivot_i)

    # Evento solo si la ultima vela cerrada acaba de confirmar una ruptura.
    latest_event = None
    for candidate in (last_bos, last_choch):
        if candidate and candidate["break_index"] == len(data) - 1:
            latest_event = candidate
    return {"bias": bias, "highs": highs, "lows": lows,
            "last_bos": last_bos, "last_choch": last_choch, "event": latest_event}


def analyze(tf, interval_ms):
    data = get_candles(tf, interval_ms)
    closes = [c["close"] for c in data]
    e20, e50 = ema(closes, EMA_FAST), ema(closes, EMA_SLOW)
    slope = ((e20[-1] / e20[-6]) - 1) * 100 if e20[-6] else 0
    adx_value = adx(data)
    if e20[-1] > e50[-1] and closes[-1] > e20[-1] and slope >= SLOPE_MIN_PERCENT and adx_value >= ADX_MIN:
        trend = "ALCISTA"
    elif e20[-1] < e50[-1] and closes[-1] < e20[-1] and slope <= -SLOPE_MIN_PERCENT and adx_value >= ADX_MIN:
        trend = "BAJISTA"
    else:
        trend = "LATERAL"
    structure = structure_analysis(data)
    return {"data": data, "trend": trend, "ema20": e20, "ema50": e50,
            "structure": structure, "candle_time": data[-1]["time"]}



def has_directional_structure(result):
    """Solo habilita gráficos con tendencia y estructura en la misma dirección."""
    trend = result["trend"]
    bias = result["structure"].get("bias")
    return (trend == "ALCISTA" and bias == "BULLISH") or (trend == "BAJISTA" and bias == "BEARISH")

def nearest_target(result):
    data = result["data"]
    price = data[-1]["close"]
    if result.get("test_target"):
        target, label = result["test_target"]
        return target, "PRÓXIMA RESISTENCIA" if result["trend"] == "ALCISTA" else "PRÓXIMO SOPORTE"
    highs, lows = result["structure"]["highs"], result["structure"]["lows"]
    if result["trend"] == "ALCISTA":
        candidates = [p for _, p in highs if p > price]
        return (min(candidates), "PRÓXIMA RESISTENCIA") if candidates else (None, None)
    if result["trend"] == "BAJISTA":
        candidates = [p for _, p in lows if p < price]
        return (max(candidates), "PRÓXIMO SOPORTE") if candidates else (None, None)
    return None, None


def draw_chart(tf, result, output_path=None, test_mode=False):
    data_all = result["data"]
    structure = result["structure"]
    chart_start = max(0, len(data_all) - CHART_CANDLES)
    events = [structure.get("last_bos"), structure.get("last_choch")]
    anchors = []
    for event in events:
        if event:
            anchors.extend([event.get("origin_index"), event.get("pivot_index")])
    anchors = [i for i in anchors if i is not None]
    if anchors:
        chart_start = min(chart_start, max(0, min(anchors) - 2))
    data = data_all[chart_start:]
    offset = chart_start
    lows = [v["low"] for v in data]
    highs = [v["high"] for v in data]
    price = data[-1]["close"]
    target, target_label = nearest_target(result)
    visible_levels = [min(lows), max(highs), price]
    if target is not None:
        visible_levels.append(float(target))
    for event in (structure.get("last_bos"), structure.get("last_choch")):
        if event:
            visible_levels.append(float(event.get("origin_price", event.get("broken_level"))))
            visible_levels.append(float(event.get("broken_level")))
    ymin, ymax = min(visible_levels), max(visible_levels)

    # Lienzo vertical 3:4 con identidad visual premium de Parfan BTC.
    fig = plt.figure(figsize=(9, 12), facecolor="#02070d")
    ax = fig.add_axes([0.055, 0.105, 0.79, 0.625])
    ax.set_facecolor("#020a0d")

    # Marco exterior azul eléctrico.
    frame = FancyBboxPatch((0.018, 0.075), 0.964, 0.68,
        boxstyle="round,pad=0.008,rounding_size=0.025",
        transform=fig.transFigure, fill=False, edgecolor="#19bfff",
        linewidth=2.0, zorder=20)
    fig.patches.append(frame)

    now = datetime.now(LOCAL_TZ)
    tf_label = {"5m": "5 MINUTOS (M5)", "15m": "15 MINUTOS (M15)",
                "1h": "1 HORA (H1)"}[tf]
    fig.text(0.50, 0.955, "BTC/USDT", ha="center", va="center",
             color="#f3f7fb", fontsize=27, fontweight="bold")
    fig.text(0.965, 0.963, now.strftime("%d %b %Y"),
             ha="right", va="center", color="#f3f7fb", fontsize=11)
    fig.text(0.965, 0.932, now.strftime("%H:%M (UTC-3)"),
             ha="right", va="center", color="#dce8f2", fontsize=11)
    fig.text(0.50, 0.910, "ANÁLISIS DE ESTRUCTURA",
             ha="center", va="center", color="#eaf7ff",
             fontsize=15, fontweight="bold")
    fig.text(0.50, 0.815, tf_label, ha="center", va="center",
             color="#ffffff", fontsize=20, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.55", fc="#061522",
                       ec="#20bfff", lw=2.0))
    trend = result["trend"]
    trend_color = "#20e66b" if trend == "ALCISTA" else "#ff4655"
    fig.text(0.075, 0.825, trend, ha="left", va="center",
             color=trend_color, fontsize=23, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.52", fc="#03120d" if trend == "ALCISTA" else "#1b080b",
                       ec=trend_color, lw=2.2))

    # Velas reales de BingX: verde alcista y rojo bajista.
    for i, candle in enumerate(data):
        color = "#00e65b" if candle["close"] >= candle["open"] else "#ff3d45"
        ax.vlines(i, candle["low"], candle["high"], color=color, linewidth=1.35, zorder=3)
        body_low = min(candle["open"], candle["close"])
        body_height = max(abs(candle["close"] - candle["open"]), price * 0.000012)
        ax.add_patch(Rectangle((i - 0.34, body_low), 0.68, body_height,
                               facecolor=color, edgecolor=color, linewidth=0.65, zorder=4))

    # CHoCH marca el nivel roto. BOS marca el origen del impulso que produjo
    # ese cambio: en alcista queda debajo (verde agua); en bajista, encima (rojo).
    choch = structure.get("last_choch")
    bos = structure.get("last_bos")
    plotted = []

    if choch:
        # CHoCH: segmento horizontal desde la vela del pivote quebrado
        # hasta la vela que confirma la ruptura; nunca continúa al eje de precios.
        ci = choch.get("pivot_index", choch["break_index"])
        bi = choch["break_index"]
        cy = float(choch["broken_level"])
        if (ci is not None and bi is not None and
                offset <= ci < len(data_all) and offset <= bi < len(data_all)):
            plotted.append(("choch", "CHoCH", ci-offset, bi-offset, cy,
                            "#ec35e8", choch["direction"]))

        # Para la estructura vigente, el BOS visual es el extremo del impulso
        # que produjo el CHoCH. No reutilizar un BOS viejo de la tendencia opuesta.
        oi = choch.get("origin_index")
        oy = float(choch["origin_price"])
        if oi is not None and offset <= oi < len(data_all):
            bullish = choch["direction"] == "ALCISTA"
            plotted.append(("bos", "BOS", oi-offset, len(data) + 1.0, oy,
                            "#19e6df" if bullish else "#ff4655", choch["direction"]))
    elif bos:
        # Si todavía no existe CHoCH, mostrar el último BOS confirmado.
        oi = bos.get("origin_index")
        oy = float(bos["origin_price"])
        if oi is not None and offset <= oi < len(data_all):
            plotted.append(("bos", "BOS", oi-offset, len(data) + 1.0, oy,
                            "#19e6df" if bos["direction"] == "ALCISTA" else "#ff4655",
                            bos["direction"]))

    # BOS se prolonga al eje de precios; CHoCH termina exactamente en la vela de ruptura.
    for key, label, x0, x1, level, color, direction in plotted:
        ax.plot([x0, x1], [level, level], color=color,
                linewidth=2.2, linestyle=(0, (5, 3)) if key == "choch" else "-",
                solid_capstyle="butt", zorder=7)
        ax.scatter([x0], [level], s=42, facecolors="#06111a",
                   edgecolors=color, linewidths=1.8, zorder=9)
        label_offset = 13 if key == "choch" else -15
        ax.annotate(label, (min(x0 + 2, len(data)-1), level),
                    xytext=(0, label_offset), textcoords="offset points",
                    color="white", fontsize=12, fontweight="bold",
                    ha="left", va="center", zorder=10,
                    bbox=dict(boxstyle="round,pad=0.28", fc="#06111a",
                              ec=color, lw=1.5))
        # Mostrar precio solo para BOS; el precio CHoCH no se etiqueta.
        if key == "bos":
            ax.annotate(f"{level:,.2f}", (len(data)+1.0, level),
                        xytext=(5, 0), textcoords="offset points",
                        color="#ffffff", fontsize=10, fontweight="bold",
                        ha="left", va="center", clip_on=False,
                        bbox=dict(boxstyle="square,pad=0.28", fc=color, ec=color, lw=0.8),
                        zorder=12)

    # Próxima resistencia/soporte: solo pivotes reales confirmados, sin inventar zonas.
    if target is not None:
        ax.axhline(target, color="#f4f4f4", linewidth=1.5,
                   linestyle=(0, (6, 4)), alpha=0.95, zorder=5)
        ax.annotate(target_label, (len(data)*0.34, target),
                    xytext=(0, 13), textcoords="offset points",
                    color="#ffffff", fontsize=10, fontweight="bold",
                    ha="center", va="bottom",
                    bbox=dict(boxstyle="round,pad=0.25", fc="#071019",
                              ec="#f2f2f2", lw=1.0), zorder=8)
        ax.annotate(f"{target:,.2f}", (len(data)+1.0, target),
                    xytext=(5, 0), textcoords="offset points",
                    color="#ffffff", fontsize=10, fontweight="bold",
                    ha="left", va="center", clip_on=False,
                    bbox=dict(boxstyle="round,pad=0.28", fc="#111820",
                              ec="#f2f2f2", lw=1.0), zorder=12)

    # Precio actual destacado al borde derecho.
    current_color = "#00df62" if trend == "ALCISTA" else "#ff4655"
    ax.axhline(price, color=current_color, linewidth=0.8,
               linestyle=(0, (1, 3)), alpha=0.7, zorder=2)
    ax.annotate(f"{price:,.2f}", (len(data)+1.0, price),
                xytext=(5, 0), textcoords="offset points",
                color="#06110b", fontsize=11, fontweight="bold",
                ha="left", va="center", clip_on=False,
                bbox=dict(boxstyle="larrow,pad=0.3", fc=current_color,
                          ec=current_color, lw=0.8), zorder=13)

    # Ejes y grilla sobrios para mantener legibilidad.
    ax.set_xlim(-1, len(data) + 2.5)
    padding = max((ymax-ymin)*0.08, price*0.0008)
    ax.set_ylim(ymin-padding, ymax+padding)
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", colors="#dce8f2", labelsize=10, length=0, pad=8)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:,.2f}"))
    tick_count = min(6, len(data))
    tick_positions = sorted(set(round(i*(len(data)-1)/max(1,tick_count-1))
                                for i in range(tick_count)))
    ax.set_xticks(tick_positions)
    ax.set_xticklabels([datetime.fromtimestamp(data[i]["time"]/1000, LOCAL_TZ).strftime("%H:%M")
                        for i in tick_positions], color="#c5d4df", fontsize=9)
    ax.tick_params(axis="x", colors="#c5d4df", length=0, pad=8)
    ax.grid(True, color="#23404b", linewidth=0.65, alpha=0.55)
    for side in ("top", "left", "bottom"):
        ax.spines[side].set_visible(False)
    ax.spines["right"].set_color("#dce8f2")
    ax.spines["right"].set_linewidth(1.0)

    # Brillo inferior y pie informativo sutil.
    fig.text(0.50, 0.045, "PARFAN BTC  •  ANÁLISIS TÉCNICO",
             ha="center", va="center", color="#37caff", fontsize=10,
             fontweight="bold")
    fig.savefig(output_path or CHART_FILES[tf], dpi=180, facecolor=fig.get_facecolor(),
                format="png")
    plt.close(fig)


def _interpolate_test_path(anchors, count, seed):
    """Trayectoria de prueba con ruido correlacionado y anclajes exactos."""
    import math
    rng = random.Random(seed)
    values = [0.0] * count
    for (i0, p0), (i1, p1) in zip(anchors, anchors[1:]):
        span = max(1, i1 - i0)
        shocks = []
        shock = 0.0
        for _ in range(span + 1):
            shock = 0.58 * shock + rng.gauss(0.0, 1.0)
            shocks.append(shock)
        start_shock, end_shock = shocks[0], shocks[-1]
        scale = max(abs(p0), abs(p1)) * 0.00115
        for step, i in enumerate(range(i0, i1 + 1)):
            ratio = step / span
            base = p0 + (p1 - p0) * ratio
            bridge = shocks[step] - (start_shock * (1-ratio) + end_shock * ratio)
            local_wave = 0.00028 * p0 * math.sin(i * 1.71)
            values[i] = base + bridge * scale * math.sin(math.pi * ratio) + local_wave * math.sin(math.pi * ratio)
        values[i0], values[i1] = p0, p1
    for i in range(0, anchors[0][0]):
        values[i] = anchors[0][1] + rng.gauss(0.0, anchors[0][1] * 0.00045)
    for i in range(anchors[-1][0] + 1, count):
        values[i] = anchors[-1][1] + rng.gauss(0.0, anchors[-1][1] * 0.00045)
    return values


def make_synthetic_test_result(tf, direction):
    """Crea velas OHLC plausibles y anclajes estructurales que coinciden con mechas reales."""
    interval_ms = TIMEFRAMES[tf]
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    bullish = direction == "ALCISTA"
    count = CHART_CANDLES

    if bullish:
        # Caída previa, rebote, máximo de referencia, mínimo del impulso,
        # CHoCH confirmado y continuación alcista hasta resistencia.
        anchors = [
            (0, 45600.0), (10, 44500.0), (20, 43000.0), (26, 42800.0),
            (34, 44000.0), (42, 46300.0), (48, 45500.0), (52, 44800.0),
            (56, 45050.0), (60, 44400.0), (66, 43811.10), (70, 44300.0),
            (75, 45130.0), (81, 45900.0), (88, 47000.0), (94, 47200.0),
            (99, 47144.0)
        ]
        origin_index, pivot_index, break_index = 66, 56, 75
        origin_price, broken_level = 43811.10, 45050.0
        target = 47265.0
        trend, bias, event_direction = "ALCISTA", "BULLISH", "ALCISTA"
    else:
        # Subida previa, suelo de referencia, máximo del impulso,
        # CHoCH confirmado y continuación bajista hasta soporte.
        anchors = [
            (0, 42800.0), (10, 43900.0), (20, 45500.0), (30, 46300.0),
            (38, 45500.0), (44, 45100.0), (50, 44750.0), (54, 44950.0),
            (58, 45400.0), (62, 45800.0), (66, 46188.0), (70, 45600.0),
            (75, 44880.0), (82, 44000.0), (90, 43000.0), (99, 42856.0)
        ]
        origin_index, pivot_index, break_index = 66, 54, 75
        origin_price, broken_level = 46188.0, 44950.0
        target = 42700.0
        trend, bias, event_direction = "BAJISTA", "BEARISH", "BAJISTA"

    seed = (sum(ord(ch) for ch in tf) * 1009) + (17 if bullish else 31)
    rng = random.Random(seed)
    closes = _interpolate_test_path(anchors, count, seed)
    data = []
    previous_close = closes[0]
    for i, close in enumerate(closes):
        open_price = previous_close + rng.gauss(0.0, close * 0.00038)
        wick_up = abs(rng.gauss(close * 0.00042, close * 0.00016))
        wick_down = abs(rng.gauss(close * 0.00042, close * 0.00016))
        high = max(open_price, close) + wick_up
        low = min(open_price, close) - wick_down
        data.append({
            "time": now_ms - (count - 1 - i) * interval_ms,
            "open": open_price, "high": high, "low": low,
            "close": close, "volume": rng.uniform(0.7, 1.4)
        })
        previous_close = close

    # La mecha exacta del origen determina el nivel BOS.
    # El pivote exacto determina el nivel CHoCH.
    if bullish:
        data[origin_index].update({
            "open": 43920.0, "high": 43960.0,
            "low": origin_price, "close": 43900.0
        })
        data[pivot_index].update({
            "open": 44970.0, "high": broken_level,
            "low": 44920.0, "close": 44995.0
        })
        data[break_index].update({
            "open": 44950.0, "high": 45200.0,
            "low": 44900.0, "close": 45130.0
        })
        data[-1].update({
            "open": 47080.0, "high": 47200.0,
            "low": 47050.0, "close": 47144.0
        })
        highs = [(94, target)]
        lows = [(origin_index, origin_price)]
    else:
        data[origin_index].update({
            "open": 46120.0, "high": origin_price,
            "low": 46050.0, "close": 46090.0
        })
        data[pivot_index].update({
            "open": 45020.0, "high": 45080.0,
            "low": broken_level, "close": 45000.0
        })
        data[break_index].update({
            "open": 45020.0, "high": 45070.0,
            "low": 44780.0, "close": 44880.0
        })
        data[-1].update({
            "open": 42920.0, "high": 42980.0,
            "low": 42790.0, "close": 42856.0
        })
        highs = [(origin_index, origin_price)]
        lows = [(94, target)]

    # Validación OHLC y comprobación de que el CHoCH ocurre antes de las últimas velas.
    for candle in data:
        assert candle["low"] <= min(candle["open"], candle["close"])
        assert candle["high"] >= max(candle["open"], candle["close"])
    assert data[origin_index]["low" if bullish else "high"] == origin_price
    assert data[pivot_index]["high" if bullish else "low"] == broken_level
    assert (data[break_index]["close"] > broken_level if bullish
            else data[break_index]["close"] < broken_level)
    assert break_index < count - 1
    assert (data[-1]["close"] > broken_level if bullish
            else data[-1]["close"] < broken_level)

    event = {
        "type": "CHoCH", "direction": event_direction,
        "broken_level": broken_level,
        "origin_index": origin_index, "origin_price": origin_price,
        "pivot_index": pivot_index, "break_index": break_index,
        "time": data[break_index]["time"]
    }
    structure = {
        "bias": bias, "highs": highs, "lows": lows,
        "last_bos": None, "last_choch": event, "event": event
    }
    return {
        "data": data, "trend": trend, "ema20": [], "ema50": [],
        "structure": structure, "candle_time": data[-1]["time"],
        "test_target": (target, "PRÓXIMA RESISTENCIA" if bullish else "PRÓXIMO SOPORTE")
    }



def send_six_directional_test_images():
    """Envía 2 direcciones x 3 temporalidades sin consultar BingX ni tocar el estado real."""
    sent = 0
    for tf in TIMEFRAMES:
        for direction in ("ALCISTA", "BAJISTA"):
            result = make_synthetic_test_result(tf, direction)
            filename = f"parfan_test_{direction.lower()}_{tf}.png"
            draw_chart(tf, result, output_path=filename, test_mode=True)
            caption = (
                f"PRUEBA VISUAL — BTC/USDT — {tf.upper()} — {direction}\n"
                "Diseño de referencia Parfan BTC | BOS desde mecha de origen\n"
                "CHoCH termina en la vela de ruptura. Datos simulados; no son señales reales."
            )
            send_telegram_photo(filename, caption)
            print(f"PRUEBA enviada: {direction} {tf}")
            sent += 1
    print(f"PRUEBA COMPLETADA: {sent}/6 imágenes enviadas a Telegram.")


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)


def event_key(event):
    if not event: return None
    return f"{event['type']}:{event['direction']}:{event['time']}:{event['origin_price']:.8f}"


def send_telegram_photo(path, caption):
    token, chat_id = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("Faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID en GitHub Secrets")
    boundary = "----ParfanBTCTrendBoundary"
    body = bytearray()
    for key, value in (("chat_id", chat_id), ("caption", caption)):
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode())
    with open(path, "rb") as f: photo = f.read()
    body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{os.path.basename(path)}\"\r\n".encode())
    body.extend(b"Content-Type: image/png\r\n\r\n" + photo + b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendPhoto", data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST")
    with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(f"Telegram rechazó {path}: {result}")


def caption_for(tf, result, event, trend_changed):
    trend = result["trend"]
    lines = [f"BTC/USDT — {tf.upper()} | {trend}"]
    if trend_changed: lines.append("CAMBIO DE TENDENCIA")
    if event:
        lines.append(f"{event['type']} {event['direction']} | Origen del impulso: {event['origin_price']:,.2f}")
    else:
        lines.append("Estructura: sin ruptura nueva en la última vela cerrada")
    lines.append("Análisis informativo. No ejecuta operaciones.")
    return "\n".join(lines)[:1024]


def main():
    force_test = os.environ.get("FORCE_TELEGRAM_TEST", "").strip().lower() in ("1", "true", "yes", "on")
    if force_test:
        # Modo aislado: seis gráficos sintéticos, sin llamadas a BingX y sin cambiar el estado real.
        send_six_directional_test_images()
        return

    previous = load_state()
    results, errors = {}, []
    for tf, interval_ms in TIMEFRAMES.items():
        try:
            results[tf] = analyze(tf, interval_ms)
        except Exception as exc:
            errors.append(f"{tf}: {exc}")
            print(f"ERROR {tf}: {exc}")
    if len(results) != len(TIMEFRAMES):
        raise RuntimeError("Analisis incompleto; no se envian imagenes ni se actualiza estado. " + "; ".join(errors))

    eligible = {tf: result for tf, result in results.items() if has_directional_structure(result)}
    updated = dict(previous)
    initial = not any(tf in previous for tf in TIMEFRAMES)
    trend_changes, event_changes = {}, {}
    for tf, result in results.items():
        old = previous.get(tf, {})
        event = result["structure"].get("event")
        key = event_key(event)
        updated[tf] = {"trend": result["trend"], "event_key": key or old.get("event_key"),
                       "candle_time": result["candle_time"]}

    if not eligible:
        print("Sin estructuras alcistas o bajistas confirmadas. No se generan ni envian imagenes.")
        save_state(updated)
        return

    for tf, result in eligible.items():
        old = previous.get(tf, {})
        trend_changes[tf] = initial or old.get("trend") != result["trend"]
        event = result["structure"].get("event")
        key = event_key(event)
        event_changes[tf] = bool(key and key != old.get("event_key"))

    should_send = initial or any(trend_changes.values()) or any(event_changes.values())
    if should_send:
        for tf, result in eligible.items():
            draw_chart(tf, result)
        for tf, result in eligible.items():
            event = result["structure"].get("event") if event_changes[tf] else None
            caption = caption_for(tf, result, event, trend_changes[tf])
            send_telegram_photo(CHART_FILES[tf], caption)
            print(f"Imagen {tf} enviada a Telegram")
    else:
        print("Sin cambios direccionales ni BOS/CHoCH nuevos. No se envian alertas.")

    save_state(updated)

if __name__ == "__main__":
    main()
