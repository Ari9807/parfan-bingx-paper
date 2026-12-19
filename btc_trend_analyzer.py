# -*- coding: utf-8 -*-
""" BTC TREND ANALYZER BTC-USDT | 5m, 15m, 1h | EMA/ADX/RSI + estructura BOS/CHoCH. Env铆a una imagen cuadrada a Telegram cuando cambia la tendencia o aparece un BOS/CHoCH nuevo. No ejecuta operaciones. """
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
from matplotlib.patches import Rectangle

BASE_URL = "https://open-api.bingx.com"
KLINES_PATH = "/openApi/swap/v3/quote/klines"
SYMBOL = "BTC-USDT"
TIMEFRAMES = {"5m": 300_000, "15m": 900_000, "1h": 3_600_000}
STATE_FILE = "btc_trend_state.json"
CHART_FILE = "btc_trend_alert.png"
EMA_FAST, EMA_SLOW = 20, 50
RSI_PERIOD, ADX_PERIOD = 14, 14
ADX_MIN = 18.0
SLOPE_MIN_PERCENT = 0.08
PIVOT_LEFT = 3
PIVOT_RIGHT = 3
CHART_CANDLES = 90
TIMEOUT = 25


def bingx_get(url):
    last_error = "error desconocido"
    for attempt in range(4):
        req = urllib.request.Request(url, headers={"User-Agent": "BTCTrendAnalyzer/1.0"})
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
            time.sleep(3 * (2 ** attempt))
    raise RuntimeError(f"No se pudo consultar BingX: {last_error}")


def get_candles(interval, interval_ms, limit=250):
    query = urllib.parse.urlencode({"symbol": SYMBOL, "interval": interval, "limit": limit})
    rows = bingx_get(f"{BASE_URL}{KLINES_PATH}?{query}")
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    by_time = {}
    for row in rows:
        if isinstance(row, dict):
            ts = int(row.get("time", row.get("openTime", 0)))
            item = {
                "time": ts, "open": float(row["open"]), "high": float(row["high"]),
                "low": float(row["low"]), "close": float(row["close"]),
                "volume": float(row.get("volume", 0) or 0),
            }
            close_time = ts + interval_ms
        else:
            ts = int(row[0])
            item = {
                "time": ts, "open": float(row[1]), "high": float(row[2]),
                "low": float(row[3]), "close": float(row[4]),
                "volume": float(row[5]) if len(row) > 5 else 0.0,
            }
            close_time = int(row[6]) + 1 if len(row) > 6 else ts + interval_ms
        if close_time <= now_ms:
            by_time[ts] = item
    result = [by_time[t] for t in sorted(by_time)]
    if len(result) < 80:
        raise RuntimeError(f"Velas cerradas insuficientes en {interval}: {len(result)}")
    return result


def ema(values, period):
    alpha = 2.0 / (period + 1.0)
    out = [sum(values[:period]) / period]
    for value in values[period:]:
        out.append(alpha * value + (1.0 - alpha) * out[-1])
    return out


def rsi(values, period=RSI_PERIOD):
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]
    gain = sum(gains[:period]) / period
    loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        gain = (gain * (period - 1) + gains[i]) / period
        loss = (loss * (period - 1) + losses[i]) / period
    if loss == 0:
        return 100.0 if gain > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + gain / loss)


def adx(candles, period=ADX_PERIOD):
    tr, plus_dm, minus_dm = [], [], []
    for i in range(1, len(candles)):
        cur, prev = candles[i], candles[i - 1]
        up = cur["high"] - prev["high"]
        down = prev["low"] - cur["low"]
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        tr.append(max(cur["high"] - cur["low"],
                      abs(cur["high"] - prev["close"]),
                      abs(cur["low"] - prev["close"])))

    def wilder(values):
        current = sum(values[:period])
        out = [current]
        for value in values[period:]:
            current = current - current / period + value
            out.append(current)
        return out

    tr_s, plus_s, minus_s = wilder(tr), wilder(plus_dm), wilder(minus_dm)
    dx = []
    for t, p, m in zip(tr_s, plus_s, minus_s):
        pdi = 100.0 * p / t if t else 0.0
        mdi = 100.0 * m / t if t else 0.0
        dx.append(100.0 * abs(pdi - mdi) / (pdi + mdi) if pdi + mdi else 0.0)
    current = sum(dx[:period]) / period
    for value in dx[period:]:
        current = (current * (period - 1) + value) / period
    return current


def find_pivots(data, left=PIVOT_LEFT, right=PIVOT_RIGHT):
    highs, lows = [], []
    for i in range(left, len(data) - right):
        high = data[i]["high"]
        low = data[i]["low"]
        if all(high > data[j]["high"] for j in range(i-left, i+right+1) if j != i):
            highs.append((i, high))
        if all(low < data[j]["low"] for j in range(i-left, i+right+1) if j != i):
            lows.append((i, low))
    return highs, lows


def structure_analysis(data):
    highs, lows = find_pivots(data)
    bias = "NEUTRAL"
    last_event = None
    used_high, used_low = None, None
    # Walk forward through closed candles, confirming pivots only after right-side bars exist.
    for i in range(len(data)):
        confirmed_highs = [(idx, price) for idx, price in highs if idx + PIVOT_RIGHT <= i]
        confirmed_lows = [(idx, price) for idx, price in lows if idx + PIVOT_RIGHT <= i]
        latest_high = confirmed_highs[-1] if confirmed_highs else None
        latest_low = confirmed_lows[-1] if confirmed_lows else None
        close = data[i]["close"]

        if latest_high and (used_high is None or latest_high[0] > used_high[0]):
            if close > latest_high[1]:
                event_type = "BOS" if bias in ("BULLISH", "NEUTRAL") else "CHoCH"
                bias = "BULLISH"
                last_event = {"type": event_type, "direction": "ALCISTA",
                              "level": latest_high[1], "index": i, "time": data[i]["time"]}
                used_high = latest_high

        if latest_low and (used_low is None or latest_low[0] > used_low[0]):
            if close < latest_low[1]:
                event_type = "BOS" if bias in ("BEARISH", "NEUTRAL") else "CHoCH"
                bias = "BEARISH"
                last_event = {"type": event_type, "direction": "BAJISTA",
                              "level": latest_low[1], "index": i, "time": data[i]["time"]}
                used_low = latest_low

    # Detecta ruptura nueva en la 煤ltima vela cerrada contra los pivotes vigentes.
    confirmed_highs = [(idx, p) for idx, p in highs if idx + PIVOT_RIGHT < len(data)]
    confirmed_lows = [(idx, p) for idx, p in lows if idx + PIVOT_RIGHT < len(data)]
    recent_event = None
    if confirmed_highs:
        idx, level = confirmed_highs[-1]
        if data[-1]["close"] > level and (last_event is None or last_event["index"] == len(data)-1):
            recent_event = last_event if last_event and last_event["index"] == len(data)-1 else None
    if confirmed_lows:
        idx, level = confirmed_lows[-1]
        if data[-1]["close"] < level and last_event and last_event["index"] == len(data)-1:
            recent_event = last_event
    if last_event and last_event["index"] == len(data) - 1:
        recent_event = last_event

    return {"bias": bias, "highs": highs, "lows": lows,
            "event": recent_event, "last_event": last_event}


def analyze(tf, interval_ms):
    data = get_candles(tf, interval_ms)
    closes = [c["close"] for c in data]
    volumes = [c["volume"] for c in data]
    e20, e50 = ema(closes, 20), ema(closes, 50)
    slope = ((e20[-1] / e20[-6]) - 1.0) * 100.0 if e20[-6] else 0.0
    adx_value = adx(data)
    rsi_value = rsi(closes)
    volume_avg = sum(volumes[-21:-1]) / 20.0
    volume_ratio = volumes[-1] / volume_avg if volume_avg else 0.0

    if e20[-1] > e50[-1] and closes[-1] > e20[-1] and slope >= SLOPE_MIN_PERCENT and adx_value >= ADX_MIN:
        trend = "ALCISTA"
    elif e20[-1] < e50[-1] and closes[-1] < e20[-1] and slope <= -SLOPE_MIN_PERCENT and adx_value >= ADX_MIN:
        trend = "BAJISTA"
    else:
        trend = "LATERAL"

    structure = structure_analysis(data)
    return {
        "data": data, "trend": trend, "price": closes[-1],
        "ema20": e20[-1], "ema50": e50[-1], "adx": adx_value,
        "rsi": rsi_value, "slope_pct": slope, "volume_ratio": volume_ratio,
        "structure": structure, "candle_time": data[-1]["time"],
    }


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


def event_key(result):
    event = result["structure"]["event"]
    if not event:
        return None
    return f"{event['type']}:{event['direction']}:{event['time']}"


def draw_chart(results, changes, initial):
    """Genera una l谩mina cuadrada 1:1 con tres marcos y resumen inferior."""
    from matplotlib.gridspec import GridSpec
    from matplotlib.patches import FancyBboxPatch

    fig = plt.figure(figsize=(12, 12), facecolor="#050b13")
    gs = GridSpec(2, 3, figure=fig, height_ratios=[1.55, 1.0],
                  hspace=0.18, wspace=0.08,
                  left=0.035, right=0.965, top=0.81, bottom=0.055)
    fig.text(0.5, 0.965, "BTC/USDT", ha="center", va="center",
             color="white", fontsize=27, fontweight="bold")
    fig.text(0.5, 0.925, "AN脕LISIS DE TENDENCIA Y ESTRUCTURA",
             ha="center", va="center", color="#d9f3ff", fontsize=15, fontweight="bold")
    fig.text(0.5, 0.887, "BOS / CHoCH", ha="center", va="center",
             color="white", fontsize=13, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.45", fc="#0646bd", ec="#168cff", lw=1.5))
    stamp = datetime.now(timezone(timedelta(hours=-3))).strftime("%d %b %Y 路 %H:%M (UTC-03)")
    fig.text(0.965, 0.985, stamp, ha="right", va="top", color="#b8d9e9", fontsize=8)

    trend_colors = {"ALCISTA": "#00e676", "BAJISTA": "#ff334f", "LATERAL": "#ffd43b"}
    titles = {"5m": "5 MINUTOS (5M)", "15m": "15 MINUTOS (15M)", "1h": "1 HORA (1H)"}
    for col, tf in enumerate(TIMEFRAMES):
        ax = fig.add_subplot(gs[0, col])
        item = results[tf]
        data = item["data"][-CHART_CANDLES:]
        offset = len(item["data"]) - len(data)
        ax.set_facecolor("#07131f")
        for local_i, candle in enumerate(data):
            up = candle["close"] >= candle["open"]
            color = "#00df82" if up else "#ff4055"
            ax.vlines(local_i, candle["low"], candle["high"], color=color, linewidth=1.05, zorder=2)
            bottom = min(candle["open"], candle["close"])
            height = max(abs(candle["close"] - candle["open"]), item["price"] * 0.000025)
            ax.add_patch(Rectangle((local_i - 0.29, bottom), 0.58, height,
                                   facecolor=color, edgecolor=color, linewidth=0.35, zorder=3))

        closes = [x["close"] for x in item["data"]]
        for period, color in ((20, "#ffcf4a"), (50, "#47baff")):
            line = ema(closes, period)
            first_index = len(closes) - len(line)
            xs, ys = [], []
            for j, value in enumerate(line):
                candle_index = first_index + j
                if candle_index >= offset:
                    xs.append(candle_index - offset)
                    ys.append(value)
            ax.plot(xs, ys, color=color, linewidth=1.0, alpha=0.95)

        st = item["structure"]
        visible_highs = [(i-offset, p) for i, p in st["highs"] if i >= offset]
        visible_lows = [(i-offset, p) for i, p in st["lows"] if i >= offset]
        for x, price in visible_highs[-4:]:
            ax.scatter(x, price, s=13, color="#ff9b71", zorder=4)
        for x, price in visible_lows[-4:]:
            ax.scatter(x, price, s=13, color="#70d6ff", zorder=4)

        # Zonas visuales aproximadas basadas en los 煤ltimos pivotes confirmados.
        if visible_highs:
            level = visible_highs[-1][1]
            band = max(item["price"] * 0.0012, (max(c["high"] for c in data)-min(c["low"] for c in data))*0.025)
            ax.axhspan(level-band, level, color="#ff334f", alpha=0.16, zorder=0)
        if visible_lows:
            level = visible_lows[-1][1]
            band = max(item["price"] * 0.0012, (max(c["high"] for c in data)-min(c["low"] for c in data))*0.025)
            ax.axhspan(level, level+band, color="#00cfff", alpha=0.16, zorder=0)

        ev = st.get("last_event")
        if ev and offset <= ev["index"] < offset + len(data):
            x = ev["index"] - offset
            y = ev["level"]
            color = "#ffffff" if ev["type"] == "BOS" else "#ff58e8"
            ax.plot([max(0, x-5), x+2], [y, y], color=color, linewidth=1.2, alpha=0.9)
            ax.annotate(ev["type"], (x, y), xytext=(0, 9), textcoords="offset points",
                        ha="center", color=color, fontsize=8, fontweight="bold",
                        bbox=dict(boxstyle="round,pad=0.25", fc="#101b2b", ec=color, lw=0.8))

        ax.set_title(titles[tf], color="white", fontsize=11, fontweight="bold", pad=9)
        ax.text(0.04, 0.96, item["trend"], transform=ax.transAxes, ha="left", va="top",
                color=trend_colors[item["trend"]], fontsize=9, fontweight="bold")
        ax.text(0.96, 0.96, f"RSI {item['rsi']:.0f} ADX {item['adx']:.0f}",
                transform=ax.transAxes, ha="right", va="top", color="#e7f4ff", fontsize=7)
        ax.grid(alpha=0.12, color="#9cc5dc")
        ax.tick_params(axis="x", bottom=False, labelbottom=False)
        ax.tick_params(axis="y", colors="#b9d2e2", labelsize=7, left=False, right=True,
                       labelleft=False, labelright=True)
        ax.yaxis.tick_right()
        from matplotlib.ticker import FuncFormatter
        ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value/1000:.1f}k"))
        for spine in ax.spines.values():
            spine.set_color("#13bdf5")
            spine.set_linewidth(1.0)
        ax.margins(x=0.025, y=0.12)

    # Panel inferior izquierdo: estado de las tres temporalidades.
    summary_ax = fig.add_subplot(gs[1, 0])
    summary_ax.set_facecolor("#07131f")
    summary_ax.set_xticks([]); summary_ax.set_yticks([])
    for sp in summary_ax.spines.values(): sp.set_color("#13bdf5")
    summary_ax.text(0.5, 0.91, "RESUMEN GENERAL", color="white", ha="center", fontsize=12, fontweight="bold")
    for y, tf in zip((0.68, 0.43, 0.18), TIMEFRAMES):
        it = results[tf]
        summary_ax.text(0.12, y, tf.upper()+":", color="white", fontsize=12, fontweight="bold")
        summary_ax.text(0.43, y, it["trend"], color=trend_colors[it["trend"]], fontsize=11, fontweight="bold")

    # Conclusi贸n central: alineaci贸n o divergencia de marcos.
    conclusion_ax = fig.add_subplot(gs[1, 1])
    conclusion_ax.set_facecolor("#07131f")
    conclusion_ax.set_xticks([]); conclusion_ax.set_yticks([])
    for sp in conclusion_ax.spines.values(): sp.set_color("#13bdf5")
    trends = [results[tf]["trend"] for tf in TIMEFRAMES]
    if trends.count("ALCISTA") >= 2:
        headline, color = "PREDOMINIO ALCISTA", "#00e676"
    elif trends.count("BAJISTA") >= 2:
        headline, color = "PREDOMINIO BAJISTA", "#ff4055"
    else:
        headline, color = "MERCADO MIXTO / LATERAL", "#ffd43b"
    conclusion_ax.text(0.5, 0.88, "CONCLUSI脫N", color="white", ha="center", fontsize=12, fontweight="bold")
    conclusion_ax.text(0.5, 0.63, headline, color=color, ha="center", fontsize=10, fontweight="bold", wrap=True)
    details = " 路 ".join(f"{tf.upper()}: {results[tf]['structure']['bias']}" for tf in TIMEFRAMES)
    conclusion_ax.text(0.5, 0.34, details, color="#dcecf7", ha="center", va="center", fontsize=9, wrap=True)
    conclusion_ax.text(0.5, 0.12, "Confirmar rupturas con vela cerrada", color="#8feaff", ha="center", fontsize=8)

    # Leyenda.
    legend_ax = fig.add_subplot(gs[1, 2])
    legend_ax.set_facecolor("#07131f")
    legend_ax.set_xticks([]); legend_ax.set_yticks([])
    for sp in legend_ax.spines.values(): sp.set_color("#13bdf5")
    legend_ax.text(0.5, 0.88, "LEYENDA", color="white", ha="center", fontsize=12, fontweight="bold")
    legend_ax.text(0.08, 0.67, "BOS", color="white", fontsize=10, fontweight="bold")
    legend_ax.text(0.38, 0.67, "Ruptura / continuaci贸n", color="#dcecf7", fontsize=8)
    legend_ax.text(0.08, 0.46, "CHoCH", color="#ff58e8", fontsize=10, fontweight="bold")
    legend_ax.text(0.38, 0.46, "Cambio de car谩cter", color="#dcecf7", fontsize=8)
    legend_ax.add_patch(Rectangle((0.08, 0.25), 0.20, 0.07, transform=legend_ax.transAxes,
                                  facecolor="#00cfff", alpha=0.35, edgecolor="#00cfff"))
    legend_ax.text(0.38, 0.28, "Demanda / soporte", color="#dcecf7", fontsize=8, va="center")
    legend_ax.add_patch(Rectangle((0.08, 0.10), 0.20, 0.07, transform=legend_ax.transAxes,
                                  facecolor="#ff334f", alpha=0.30, edgecolor="#ff334f"))
    legend_ax.text(0.38, 0.13, "Oferta / resistencia", color="#dcecf7", fontsize=8, va="center")

    fig.text(0.5, 0.018, "BTC-USDT 路 Solo velas cerradas 路 An谩lisis informativo; no ejecuta operaciones",
             ha="center", color="#9bb8ca", fontsize=7)
    fig.savefig(CHART_FILE, dpi=160, facecolor=fig.get_facecolor(), format="png")
    plt.close(fig)


def send_telegram_photo(caption):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("Faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID en GitHub Secrets")
    boundary = "----BTCTrendBoundary"
    fields = {"chat_id": chat_id, "caption": caption}
    body = bytearray()
    for key, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    with open(CHART_FILE, "rb") as f:
        photo = f.read()
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(f'Content-Disposition: form-data; name="photo"; filename="{CHART_FILE}"\r\n'.encode())
    body.extend(b"Content-Type: image/png\r\n\r\n")
    body.extend(photo)
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(f"Telegram rechaz贸 la imagen: {result}")


def make_caption(results, trend_changes, event_changes, initial):
    lines = ["BTC/USDT 鈥� AN脕LISIS DE TENDENCIA Y ESTRUCTURA"]
    if initial:
        lines.append("Estado inicial")
    for tf in TIMEFRAMES:
        r = results[tf]
        event = r["structure"]["event"]
        status = []
        if tf in trend_changes:
            status.append("CAMBIO DE TENDENCIA")
        if tf in event_changes and event:
                        status.append(
                f"{event['type']} {event['direction']} "
                f"en {event['level']:,.2f}"
            )

        lines.append(
            f"\n{tf.upper()} | {r['trend']} | "
            f"Precio: {r['price']:,.2f}"
        )
        lines.append(
            f"RSI: {r['rsi']:.1f} | ADX: {r['adx']:.1f} | "
            f"EMA 20: {r['ema20']:.2f} | EMA 50: {r['ema50']:.2f}"
        )
        lines.append(f"Estructura: {r['structure']['bias']}")

        if event:
            lines.append(
                f"Último evento: {event['type']} "
                f"{event['direction']} a {event['level']:,.2f}"
            )

        if status:
            lines.append("Aviso: " + " / ".join(status))

    return "\n".join(lines)


def main():
    previous = load_state()
    results = {}
    errors = []

    for tf, interval_ms in TIMEFRAMES.items():
        try:
            results[tf] = analyze(tf, interval_ms)
        except Exception as exc:
            errors.append(f"{tf}: {exc}")

    if errors:
        raise RuntimeError(
            "No se analizaron todas las temporalidades: "
            + " | ".join(errors)
        )

    initial = not any(tf in previous for tf in TIMEFRAMES)
    trend_changes = []
    event_changes = []
    updated = dict(previous)

    for tf, result in results.items():
        old = previous.get(tf, {})

        if initial or old.get("trend") != result["trend"]:
            trend_changes.append(tf)

        current_event_key = event_key(result)

        if current_event_key and current_event_key != old.get("event_key"):
            event_changes.append(tf)

        updated[tf] = {
            "trend": result["trend"],
            "structure_bias": result["structure"]["bias"],
            "event_key": current_event_key or old.get("event_key"),
            "candle_time": result["candle_time"],
        }

    if initial or trend_changes or event_changes:
        draw_chart(results, trend_changes, initial)
        caption = make_caption(
            results, trend_changes, event_changes, initial
        )
        send_telegram_photo(caption)
        print("Imagen enviada a Telegram.")
    else:
        print(
            "Sin cambios de tendencia ni BOS/CHoCH nuevos. "
            "No se envía alerta."
        )

    save_state(updated)


if __name__ == "__main__":
    main()
