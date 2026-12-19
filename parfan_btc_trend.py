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


LAST_BINGX_REQUEST_AT = 0.0
MIN_BINGX_REQUEST_INTERVAL = 2.5
BINGX_MAX_ATTEMPTS = 5


def bingx_get(url):
    """Consulta BingX con limitador global y backoff ante rate limits."""
    global LAST_BINGX_REQUEST_AT
    last_error = "error desconocido"

    for attempt in range(BINGX_MAX_ATTEMPTS):
        # Las tres temporalidades se consultan secuencialmente y con espacio entre solicitudes.
        elapsed = time.monotonic() - LAST_BINGX_REQUEST_AT
        if elapsed < MIN_BINGX_REQUEST_INTERVAL:
            time.sleep(MIN_BINGX_REQUEST_INTERVAL - elapsed)

        req = urllib.request.Request(
            url,
            headers={"User-Agent": "ParfanBTCTrendAnalyzer/2.1", "Accept": "application/json"},
        )
        LAST_BINGX_REQUEST_AT = time.monotonic()

        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))

            code = payload.get("code", 0)
            if code == 0:
                return payload.get("data", [])

            message = str(payload.get("msg", "Error"))
            last_error = f"BingX {code}: {message}"

            # BingX 100410 indica exceso de solicitudes. No abortar: esperar y reintentar.
            retryable = str(code) in ("100410", "100429") or str(code).startswith("5")
            if not retryable:
                raise RuntimeError(last_error)

        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}: {exc.reason}"
            if exc.code not in (418, 429) and exc.code < 500:
                raise RuntimeError(last_error) from exc
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            if retry_after:
                try:
                    delay = max(float(retry_after), 1.0)
                except ValueError:
                    delay = min(8 * (2 ** attempt), 45)
            else:
                delay = min(8 * (2 ** attempt), 45)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = str(exc)
            delay = min(4 * (2 ** attempt), 30)
        else:
            delay = min(8 * (2 ** attempt), 45)

        if attempt < BINGX_MAX_ATTEMPTS - 1:
            print(
                f"BingX temporalmente limitado o inestable. "
                f"Reintento {attempt + 1}/{BINGX_MAX_ATTEMPTS - 1} "
                f"en {delay:.0f}s. Detalle: {last_error}"
            )
            time.sleep(delay)

    raise RuntimeError(
        f"BingX siguió rechazando las solicitudes tras {BINGX_MAX_ATTEMPTS} intentos: {last_error}"
    )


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
    """Detecta rupturas usando solo pivotes confirmados al momento de cada vela.

    El origen del impulso es el último pivote opuesto que ya estaba confirmado
    cuando se produjo la ruptura. Nunca se seleccionan pivotes futuros.
    """
    highs, lows = find_pivots(data)
    high_map = {i: p for i, p in highs}
    low_map = {i: p for i, p in lows}

    active_high = active_low = None
    used_highs, used_lows = set(), set()
    bias = "NEUTRAL"
    last_bos = None
    last_choch = None
    protected_structure = None

    for i, candle in enumerate(data):
        # Un pivote situado en i-PIVOT_RIGHT recién queda confirmado en esta vela.
        confirmed_index = i - PIVOT_RIGHT
        if confirmed_index in high_map:
            active_high = (confirmed_index, high_map[confirmed_index])
        if confirmed_index in low_map:
            active_low = (confirmed_index, low_map[confirmed_index])

        close = candle["close"]
        broke_high = active_high and active_high[0] not in used_highs and close > active_high[1]
        broke_low = active_low and active_low[0] not in used_lows and close < active_low[1]

        # Si una vela rompe ambos extremos, no se inventa una dirección.
        if broke_high and broke_low:
            used_highs.add(active_high[0])
            used_lows.add(active_low[0])
            continue

        if broke_high:
            pivot_i, broken_level = active_high
            # active_low solo puede contener un mínimo confirmado antes de esta vela.
            origin = active_low if active_low and active_low[0] < i else None
            if origin is None:
                origin = (0, data[0]["low"])
            event_type = "CHoCH" if bias == "BEARISH" else "BOS"
            event = {
                "type": event_type,
                "direction": "ALCISTA",
                "broken_level": broken_level,
                "broken_pivot_index": pivot_i,
                "origin_index": origin[0],
                "origin_price": origin[1],
                "break_index": i,
                "time": candle["time"],
            }
            if event_type == "CHoCH":
                last_choch = event
                protected_structure = None
            else:
                last_bos = event
                protected_structure = {
                    "type": "MÍNIMO PROTEGIDO",
                    "direction": "ALCISTA",
                    "index": origin[0],
                    "price": origin[1],
                }
            bias = "BULLISH"
            used_highs.add(pivot_i)

        elif broke_low:
            pivot_i, broken_level = active_low
            # active_high solo puede contener un máximo confirmado antes de esta vela.
            origin = active_high if active_high and active_high[0] < i else None
            if origin is None:
                origin = (0, data[0]["high"])
            event_type = "CHoCH" if bias == "BULLISH" else "BOS"
            event = {
                "type": event_type,
                "direction": "BAJISTA",
                "broken_level": broken_level,
                "broken_pivot_index": pivot_i,
                "origin_index": origin[0],
                "origin_price": origin[1],
                "break_index": i,
                "time": candle["time"],
            }
            if event_type == "CHoCH":
                last_choch = event
                protected_structure = None
            else:
                last_bos = event
                protected_structure = {
                    "type": "MÁXIMO PROTEGIDO",
                    "direction": "BAJISTA",
                    "index": origin[0],
                    "price": origin[1],
                }
            bias = "BEARISH"
            used_lows.add(pivot_i)

    latest_event = None
    for candidate in (last_bos, last_choch):
        if candidate and candidate["break_index"] == len(data) - 1:
            latest_event = candidate

    return {
        "bias": bias,
        "highs": highs,
        "lows": lows,
        "last_bos": last_bos,
        "last_choch": last_choch,
        "protected_structure": protected_structure,
        "event": latest_event,
    }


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
    # Amplía la ventana si un último evento estructural nació antes de las
    # últimas 100 velas, para no ocultar su vela de origen.
    visible_start = max(0, len(data_all) - CHART_CANDLES)
    event_starts = []
    for event_name in ("last_bos", "last_choch"):
        event = structure.get(event_name)
        if event:
            event_starts.append(event.get("origin_index", event.get("broken_pivot_index", visible_start)))
            event_starts.append(event.get("broken_pivot_index", visible_start))
    protected = structure.get("protected_structure")
    if protected:
        event_starts.append(protected["index"])
    offset = min([visible_start] + event_starts) if event_starts else visible_start
    data = data_all[offset:]
    fig, ax = plt.subplots(figsize=(9, 12), facecolor="#030a12")  # 3:4 vertical
    ax.set_facecolor("#06111c")
    fig.subplots_adjust(left=0.055, right=0.87, top=0.77, bottom=0.105)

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

    # BOS: horizontal line begins at the origin candle of the impulse, not at the break candle.
    bos = structure.get("last_bos")
    choch = structure.get("last_choch")
    bos_label_offset = (0, 14)
    choch_label_offset = (0, 17)
    bos_label_x = None
    choch_label_x = None

    # Si BOS y CHoCH quedan próximos en el gráfico, separamos sus etiquetas
    # verticalmente para que no se tapen entre sí.
    if bos and offset <= bos["origin_index"] < len(data_all):
        bos_x0 = bos["origin_index"] - offset
        bos_label_x = min(bos_x0 + max(7, (len(data)-bos_x0)*0.35), len(data)-3)
        if choch and offset <= choch["break_index"] < len(data_all):
            ch_break_x = choch["break_index"] - offset
            ch_pivot_x = max(0, choch["broken_pivot_index"] - offset)
            choch_label_x = max(ch_pivot_x, ch_break_x-5)
            y_span = max(c["high"] for c in data) - min(c["low"] for c in data)
            same_area = (
                abs(bos_label_x-choch_label_x) < max(12, len(data)*0.14)
                and abs(bos["origin_price"]-choch["broken_level"]) < max(y_span*0.06, 0.01)
            )
            if same_area:
                bos_label_offset = (0, -30)
                choch_label_offset = (0, 25)

        # Colores fijos por dirección de la ruptura, iguales en M5, M15 y H1.
        bos_color = "#00e6c3" if bos["direction"] == "ALCISTA" else "#ff263f"
        bos_break_x = bos["break_index"] - offset
        bos_level = bos["broken_level"]
        ax.plot([bos_x0, bos_break_x], [bos_level, bos_level],
                color=bos_color, linewidth=2.5, zorder=6)
        ax.scatter([bos_break_x], [bos_level], s=95, facecolors="#06111c",
                   edgecolors=bos_color, linewidths=2.2, zorder=7)
        ax.annotate("BOS", (bos_label_x, bos_level),
                    xytext=bos_label_offset, textcoords="offset points", ha="center",
                    color="white", fontsize=14, fontweight="bold",
                    bbox=dict(boxstyle="round,pad=0.35", fc="#07131d",
                              ec=bos_color, lw=1.8), zorder=8)

    # Nivel protegido: último mínimo creciente o máximo decreciente que sostiene la estructura.
    # Se dibuja en blanco y se prolonga a la derecha para visualizar su posible invalidación.
    if protected and offset <= protected["index"] < len(data_all):
        protected_x = protected["index"] - offset
        protected_y = protected["price"]
        ax.plot([protected_x, len(data)-0.2], [protected_y, protected_y],
                color="white", linewidth=2.0, alpha=0.95, zorder=6)
        ax.scatter([protected_x], [protected_y], s=90, facecolors="#06111c",
                   edgecolors="white", linewidths=2.0, zorder=7)
        label_x = min(protected_x + max(8, (len(data)-protected_x)*0.62), len(data)-3)
        ax.annotate(protected["type"], (label_x, protected_y), xytext=(0, 15),
                    textcoords="offset points", ha="center", color="white",
                    fontsize=10, fontweight="bold",
                    bbox=dict(boxstyle="round,pad=0.3", fc="#07131d",
                              ec="white", lw=1.4), zorder=8)

    # Último CHoCH: nivel estructural roto, siempre magenta.
    if choch and offset <= choch["break_index"] < len(data_all):
        x_break = choch["break_index"] - offset
        pivot_x = max(0, choch["broken_pivot_index"] - offset)
        y = choch["broken_level"]
        ax.plot([pivot_x, x_break], [y, y], color="#ff35dc", linewidth=2.2,
                linestyle=(0, (5, 4)), zorder=6)
        ax.scatter([x_break], [y], s=90, facecolors="#06111c", edgecolors="#ff35dc",
                   linewidths=2.1, zorder=7)
        label_x = choch_label_x if choch_label_x is not None else max(pivot_x, x_break-5)
        ax.annotate("CHoCH", (label_x, y), xytext=choch_label_offset,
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
    ax.tick_params(axis="y", colors="#e7f2fa", labelsize=10, left=False, right=True,
                   labelleft=False, labelright=True, pad=8)
    ax.yaxis.tick_right()
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:,.0f}"))
    for spine in ax.spines.values():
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


def send_telegram_album(items):
    """Envía las tres temporalidades como un único álbum de Telegram."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("Faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID en GitHub Secrets")
    if len(items) < 2 or len(items) > 10:
        raise ValueError("Telegram requiere entre 2 y 10 imágenes por álbum")

    boundary = "----ParfanBTCTrendAlbumBoundary"
    media = [
        {"type": "photo", "media": f"attach://photo{index}", "caption": caption}
        for index, (path, caption) in enumerate(items)
    ]
    body = bytearray()

    def add_field(name, value):
        body.extend(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )

    add_field("chat_id", chat_id)
    add_field("media", json.dumps(media, ensure_ascii=False))

    for index, (path, _caption) in enumerate(items):
        with open(path, "rb") as image_file:
            photo = image_file.read()
        filename = os.path.basename(path)
        body.extend(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo{index}\"; filename=\"{filename}\"\r\n".encode("utf-8")
        )
        body.extend(b"Content-Type: image/png\r\n\r\n" + photo + b"\r\n")

    body.extend(f"--{boundary}--\r\n".encode("utf-8"))
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMediaGroup",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok") or len(result.get("result", [])) != len(items):
        raise RuntimeError(f"Telegram no confirmó el álbum completo: {result}")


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

    initial = not any(tf in previous for tf in TIMEFRAMES)
    trend_changes, event_changes = {}, {}
    updated = dict(previous)
    for tf, result in results.items():
        old = previous.get(tf, {})
        trend_changed = initial or old.get("trend") != result["trend"]
        event = result["structure"].get("event")
        key = event_key(event)
        event_changed = bool(key and key != old.get("event_key"))
        trend_changes[tf] = trend_changed
        event_changes[tf] = event_changed
        updated[tf] = {"trend": result["trend"], "event_key": key or old.get("event_key"),
                       "candle_time": result["candle_time"]}

    force_test = os.environ.get("PARFAN_TEST_IMAGES") == "1"
    should_send = force_test or initial or any(trend_changes.values()) or any(event_changes.values())
    if should_send:
        if force_test:
            print("MODO DE PRUEBA: envío forzado de M5, M15 y H1")
        # Primero genera las tres imágenes; solo después las manda, evitando envíos parciales por render.
        for tf in TIMEFRAMES:
            draw_chart(tf, results[tf])
        album_items = []
        for tf in TIMEFRAMES:
            event = results[tf]["structure"].get("event") if event_changes[tf] else None
            album_items.append((
                CHART_FILES[tf],
                caption_for(tf, results[tf], event, trend_changes[tf]),
            ))
        send_telegram_album(album_items)
        print("Álbum M5 + M15 + H1 enviado a Telegram")
    else:
        print("Sin cambios de tendencia ni BOS/CHoCH nuevos. No se envian alertas.")

    save_state(updated)


if __name__ == "__main__":
    main()
