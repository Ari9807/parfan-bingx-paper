# -*- coding: utf-8 -*-
"""Parfan BTC Trend Analyzer — BTC-USDT / M5, M15, H1.
Analisis informativo. Solo velas cerradas. No ejecuta operaciones.
Envía tres imágenes verticales 3:4 (una por temporalidad) a Telegram.
"""
import json
import os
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
    highs, lows = result["structure"]["highs"], result["structure"]["lows"]
    if result["trend"] == "ALCISTA":
        candidates = [p for _, p in highs if p > price]
        return (min(candidates), "PRÓXIMA RESISTENCIA") if candidates else (None, None)
    if result["trend"] == "BAJISTA":
        candidates = [p for _, p in lows if p < price]
        return (max(candidates), "PRÓXIMO SOPORTE") if candidates else (None, None)
    return None, None


def draw_chart(tf, result):
    data_all = result["data"]
    structure = result["structure"]
    chart_start = max(0, len(data_all) - CHART_CANDLES)
    events = [structure.get("last_bos"), structure.get("last_choch")]
    origins = [e["origin_index"] for e in events if e]
    if origins:
        chart_start = min(chart_start, max(0, min(origins) - 2))
    data = data_all[chart_start:]
    offset = chart_start

    # Estetica tipo TradingView: grafico limpio, sin indicadores ni paneles.
    fig, ax = plt.subplots(figsize=(9, 12), facecolor="#000000")
    ax.set_facecolor("#000000")
    fig.subplots_adjust(left=0.035, right=0.84, top=0.975, bottom=0.075)

    xs = list(range(len(data)))
    for i, candle in enumerate(data):
        bullish = candle["close"] >= candle["open"]
        color = "#26c6da" if bullish else "#e87983"
        ax.vlines(i, candle["low"], candle["high"], color=color, linewidth=1.25, zorder=3)
        body_low = min(candle["open"], candle["close"])
        body_height = max(abs(candle["close"] - candle["open"]), candle["close"] * 0.00001)
        ax.add_patch(Rectangle((i - 0.34, body_low), 0.68, body_height,
                               facecolor=color, edgecolor=color, linewidth=0.55, zorder=4))

    # Precio actual discreto, como referencia visual del eje derecho.
    last_price = data[-1]["close"]
    ax.axhline(last_price, color="#a64b59", linewidth=0.8,
               linestyle=(0, (1, 3)), alpha=0.85, zorder=1)

    # Dibuja BOS y CHoCH con sus niveles reales. Si quedan cerca,
    # separa visualmente las etiquetas sin alterar la altura de las lineas.
    bos = structure.get("last_bos")
    choch = structure.get("last_choch")
    plotted = []
    for key, event, label in (("bos", bos, "BOS"), ("choch", choch, "CHoCH")):
        if not event:
            continue
        if key == "bos":
            anchor_index = event.get("origin_index")
            level = float(event["origin_price"])
        else:
            anchor_index = event.get("pivot_index", event["break_index"])
            level = float(event["broken_level"])
        if anchor_index is None or not (offset <= anchor_index < len(data_all)):
            continue
        x0 = anchor_index - offset
        color = "#26c6da" if event["direction"] == "ALCISTA" else "#e34b5b"
        ax.plot([x0, len(data) + 1.1], [level, level], color=color,
                linewidth=2.1, solid_capstyle="butt", zorder=6)
        plotted.append((key, label, event, x0, level, color))

    close_levels = (len(plotted) == 2 and
                    abs(plotted[0][4] - plotted[1][4]) <= (max(highs) - min(lows)) * 0.035)
    for key, label, event, x0, level, color in plotted:
        # BOS arriba y CHoCH abajo cuando comparten una zona de precio.
        if close_levels:
            label_offset = 15 if key == "bos" else -17
            price_offset = 12 if key == "bos" else -12
        else:
            label_offset = 11
            price_offset = 0
        ax.annotate(label, (min(x0 + 3, len(data)-1), level),
                    xytext=(0, label_offset), textcoords="offset points",
                    color="white", fontsize=13, fontweight="bold",
                    ha="left", va="center", zorder=9,
                    bbox=dict(boxstyle="round,pad=0.18", fc="#080808",
                              ec=color, lw=0.9))
        ax.annotate(f"{level:,.2f}", (len(data)+1.05, level),
                    xytext=(5, price_offset), textcoords="offset points",
                    color="white", fontsize=12, fontweight="bold",
                    ha="left", va="center", clip_on=False,
                    bbox=dict(boxstyle="square,pad=0.3", fc=color, ec=color),
                    zorder=10)

    # Escala de precios a la derecha y eje temporal abajo, sin adornos extra.
    ax.set_xlim(-1, len(data) + 2.5)
    lows = [v["low"] for v in data]
    highs = [v["high"] for v in data]
    ymin, ymax = min(lows), max(highs)
    padding = max((ymax - ymin) * 0.08, last_price * 0.0005)
    ax.set_ylim(ymin - padding, ymax + padding)
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", colors="#dddddd", labelsize=11, length=0, pad=9)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:,.2f}"))
    tick_count = min(6, len(data))
    tick_positions = sorted(set(round(i * (len(data)-1) / max(1, tick_count-1)) for i in range(tick_count)))
    ax.set_xticks(tick_positions)
    ax.set_xticklabels([datetime.fromtimestamp(data[i]["time"]/1000, LOCAL_TZ).strftime("%H:%M")
                        for i in tick_positions], color="#bdbdbd", fontsize=9)
    ax.tick_params(axis="x", colors="#bdbdbd", length=0, pad=8)
    ax.grid(True, color="#444444", linewidth=0.65, alpha=0.65)
    for side in ("top", "left", "bottom"):
        ax.spines[side].set_visible(False)
    ax.spines["right"].set_color("#666666")
    ax.spines["right"].set_linewidth(0.7)

    fig.savefig(CHART_FILES[tf], dpi=180, facecolor="#000000", format="png")
    plt.close(fig)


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

    # Excluye rangos, consolidaciones y temporalidades sin estructura direccional confirmada.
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

    force_test = os.environ.get("FORCE_TELEGRAM_TEST", "").strip().lower() in ("1", "true", "yes", "on")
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

    should_send = force_test or initial or any(trend_changes.values()) or any(event_changes.values())
    if should_send:
        # Solo genera gráficos direccionales; los laterales no se dibujan ni se envian.
        for tf, result in eligible.items():
            draw_chart(tf, result)
        for tf, result in eligible.items():
            event = result["structure"].get("event") if event_changes[tf] else None
            caption = caption_for(tf, result, event, trend_changes[tf])
            if force_test:
                caption = "PRUEBA MANUAL — " + caption
            send_telegram_photo(CHART_FILES[tf], caption)
            print(f"Imagen {tf} enviada a Telegram" + (" (prueba manual)" if force_test else ""))
    else:
        print("Sin cambios direccionales ni BOS/CHoCH nuevos. No se envian alertas.")

    save_state(updated)

if __name__ == "__main__":
    main()
