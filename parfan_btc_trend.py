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
                     "break_index": i, "time": candle["time"]}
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
                     "break_index": i, "time": candle["time"]}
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
    # Mantiene visible el origen del ultimo BOS y el ultimo CHoCH aunque sean
    # anteriores a las 100 velas habituales del grafico.
    chart_start = max(0, len(data_all) - CHART_CANDLES)
    last_bos = structure.get("last_bos")
    last_choch = structure.get("last_choch")
    required_starts = []
    if last_bos:
        required_starts.append(max(0, last_bos["origin_index"] - 2))
    if last_choch:
        required_starts.append(max(0, last_choch["break_index"] - 18))
    if required_starts:
        chart_start = min(chart_start, min(required_starts))
    data = data_all[chart_start:]
    offset = chart_start
    fig, ax = plt.subplots(figsize=(9, 12), facecolor="#030a12")  # 3:4 vertical
    ax.set_facecolor("#06111c")
    # Reserva una franja amplia a la derecha para que los precios no queden
    # pegados ni tapados por el borde vertical del grafico.
    fig.subplots_adjust(left=0.055, right=0.78, top=0.77, bottom=0.105)

    stamp = datetime.now(LOCAL_TZ).strftime("%d %b %Y  ·  %H:%M (UTC-3)")
    fig.text(0.5, 0.965, "BTC/USDT", ha="center", va="center", color="#f3f7fb",
             fontsize=29, fontweight="bold")
    fig.text(0.5, 0.925, "ANÁLISIS DE ESTRUCTURA", ha="center", va="center",
             color="#d8f3ff", fontsize=14, fontweight="bold")
    fig.text(0.97, 0.985, stamp, ha="right", va="top", color="#c8d8e4", fontsize=8)
    title = {"5m": "5 MINUTOS (M5)", "15m": "15 MINUTOS (M15)", "1h": "1 HORA (H1)"}[tf]
    fig.text(0.5, 0.855, title, ha="center", va="center", color="white", fontsize=19,
             fontweight="bold", bbox=dict(boxstyle="round,pad=0.55", fc="#071a2a", ec="#00bfff", lw=2))

    trend = result["trend"]
    trend_color = {"ALCISTA": "#00e64d", "BAJISTA": "#ff263f", "LATERAL": "#ffd34d"}[trend]
    fig.text(0.105, 0.795, trend, ha="left", va="center", color=trend_color,
             fontsize=17, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.4", fc="#07131d", ec=trend_color, lw=1.7))

    for i, c in enumerate(data):
        up = c["close"] >= c["open"]
        color = "#00df82" if up else "#ff334f"
        ax.vlines(i, c["low"], c["high"], color=color, linewidth=1.15, zorder=2)
        bottom = min(c["open"], c["close"])
        height = max(abs(c["close"] - c["open"]), max(c["close"] * 0.000015, 0.01))
        ax.add_patch(Rectangle((i-0.31, bottom), 0.62, height, facecolor=color,
                               edgecolor=color, linewidth=0.4, zorder=3))

    for period, color, width in ((EMA_FAST, "#ffca28", 2.0), (EMA_SLOW, "#21baff", 2.0)):
        values = result["ema20"] if period == EMA_FAST else result["ema50"]
        start = len(data_all) - len(values)
        xs = [start+j-offset for j in range(len(values)) if start+j >= offset]
        ys = [values[j] for j in range(len(values)) if start+j >= offset]
        ax.plot(xs, ys, color=color, linewidth=width, zorder=4)

    visible_highs = [(i-offset, p) for i, p in structure["highs"] if offset <= i < len(data_all)]
    visible_lows = [(i-offset, p) for i, p in structure["lows"] if offset <= i < len(data_all)]
    for x, p in visible_highs[-5:]: ax.scatter(x, p, s=28, color="#ff9866", zorder=5)
    for x, p in visible_lows[-5:]: ax.scatter(x, p, s=28, color="#48dff2", zorder=5)

    # BOS: solo se dibuja el BOS vigente. Tras un CHoCH, el BOS de la tendencia anterior se invalida.
    # La línea nace en el pivot opuesto que marca el inicio del impulso y conserva su color direccional.
    bos = structure.get("last_bos")
    if bos and offset <= bos["origin_index"] < len(data_all):
        x0 = bos["origin_index"] - offset
        y = bos["origin_price"]
        bos_color = "#00e6c3" if bos["direction"] == "ALCISTA" else "#ff263f"
        ax.plot([x0, len(data)-0.2], [y, y], color=bos_color, linewidth=2.5, zorder=6)
        ax.scatter([x0], [y], s=95, facecolors="#06111c", edgecolors=bos_color, linewidths=2.2, zorder=7)
        ax.annotate("BOS", (min(x0+max(7, (len(data)-x0)*0.35), len(data)-3), y),
                    xytext=(0, 14), textcoords="offset points", ha="center", color="white",
                    fontsize=14, fontweight="bold",
                    bbox=dict(boxstyle="round,pad=0.35", fc="#07131d", ec=bos_color, lw=1.8), zorder=8)

    # Ultimo CHoCH: nivel estructural roto, en magenta y discontinuo.
    choch = structure.get("last_choch")
    if choch and offset <= choch["break_index"] < len(data_all):
        x_break = choch["break_index"] - offset
        y = choch["broken_level"]
        pivot_x = max(0, x_break - 12)
        ax.plot([pivot_x, x_break], [y, y], color="#ff35dc", linewidth=2.2,
                linestyle=(0, (5, 4)), zorder=6)
        ax.scatter([x_break], [y], s=90, facecolors="#06111c", edgecolors="#ff35dc",
                   linewidths=2.1, zorder=7)
        ax.annotate("CHoCH", (max(pivot_x, x_break-5), y), xytext=(0, 17),
                    textcoords="offset points", ha="center", color="white", fontsize=13,
                    fontweight="bold", bbox=dict(boxstyle="round,pad=0.35", fc="#07131d",
                    ec="#ff35dc", lw=1.8), zorder=8)

    target, target_label = nearest_target(result)
    if target is not None:
        ax.axhline(target, color="white", linewidth=1.7, linestyle=(0, (5, 4)), alpha=0.95, zorder=5)
        ax.text(0.46, target, target_label, transform=ax.get_yaxis_transform(),
                color="white", fontsize=10, fontweight="bold", ha="center", va="bottom",
                bbox=dict(boxstyle="round,pad=0.3", fc="#07131d", ec="#dce9f4", lw=1.0))

    ax.grid(alpha=0.13, color="#9cc5dc", linewidth=0.7)
    ax.tick_params(axis="x", bottom=False, labelbottom=False)
    ax.tick_params(axis="y", colors="#f2f7fc", labelsize=15, left=False, right=True,
                   labelleft=False, labelright=True, pad=13)
    ax.yaxis.tick_right()
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:,.0f}"))
    for side, spine in ax.spines.items():
        if side == "right":
            spine.set_visible(False)
        else:
            spine.set_color("#00bfff"); spine.set_linewidth(1.8)
    ax.margins(x=0.025, y=0.13)
    ax.set_xlim(-1, len(data)+2)

    # Marco luminoso y pie discreto, sin paneles de RSI/ADX, resumen ni leyenda.
    frame = FancyBboxPatch((0.018, 0.055), 0.86, 0.765, transform=fig.transFigure,
                           boxstyle="round,pad=0.012,rounding_size=0.025", fill=False,
                           edgecolor="#00bfff", linewidth=2.0, zorder=10)
    fig.add_artist(frame)
    fig.text(0.5, 0.025, "PARFAN TRADING ENGINE  ·  SOLO VELAS CERRADAS",
             ha="center", va="center", color="#75cbe9", fontsize=8)
    fig.savefig(CHART_FILES[tf], dpi=160, facecolor=fig.get_facecolor(), format="png")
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
