# -*- coding: utf-8 -*-
"""Parfan BTC M1/M5: análisis estructural BOS/CHoCH. Solo alertas; no opera."""
import json, os, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

BASE = "https://open-api.bingx.com/openApi/swap/v3/quote/klines"
SYMBOL = "BTC-USDT"
TZ = timezone(timedelta(hours=-3))
LEFT = RIGHT = 2
CANDLES = 90
TIMEFRAMES = {"1m": {"label": "M1", "ms": 60_000}, "5m": {"label": "M5", "ms": 300_000}}

def fetch(interval, interval_ms):
    q = urllib.parse.urlencode({"symbol": SYMBOL, "interval": interval, "limit": 250})
    req = urllib.request.Request(BASE + "?" + q, headers={"User-Agent": "ParfanBTC/1.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        payload = json.loads(r.read().decode())
    if payload.get("code") != 0:
        raise RuntimeError(f"BingX {interval}: {payload}")
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    out = {}
    for row in payload.get("data", []):
        if isinstance(row, dict):
            t = int(row.get("time", row.get("openTime", 0)))
            candle = {"time": t, "open": float(row["open"]), "high": float(row["high"]),
                      "low": float(row["low"]), "close": float(row["close"])}
            close_time = t + interval_ms
        else:
            t = int(row[0])
            candle = {"time": t, "open": float(row[1]), "high": float(row[2]),
                      "low": float(row[3]), "close": float(row[4])}
            close_time = int(row[6]) + 1 if len(row) > 6 else t + interval_ms
        if close_time <= now:
            out[t] = candle
    data = [out[k] for k in sorted(out)]
    if len(data) < 80:
        raise RuntimeError(f"Velas cerradas insuficientes en {interval}: {len(data)}")
    return data

def pivots(data):
    highs, lows = [], []
    for i in range(LEFT, len(data) - RIGHT):
        h, l = data[i]["high"], data[i]["low"]
        if all(h > data[j]["high"] for j in range(i-LEFT, i+RIGHT+1) if j != i):
            highs.append((i, h))
        if all(l < data[j]["low"] for j in range(i-LEFT, i+RIGHT+1) if j != i):
            lows.append((i, l))
    return highs, lows

def analyze(data):
    highs, lows = pivots(data)
    bias, event = "LATERAL", None
    used_h = used_l = -1
    last_h = last_l = None
    for i, candle in enumerate(data):
        hs = [p for p in highs if p[0] + RIGHT <= i]
        ls = [p for p in lows if p[0] + RIGHT <= i]
        if hs: last_h = hs[-1]
        if ls: last_l = ls[-1]
        if last_h and last_h[0] > used_h and i > last_h[0] + RIGHT and candle["close"] > last_h[1]:
            direction = "ALCISTA"
            kind = "CHoCH" if bias == "BAJISTA" else "BOS"
            start = max(0, last_h[0] - RIGHT)
            impulse = min(range(start, last_h[0] + 1), key=lambda x: data[x]["low"])
            event = {"type": kind, "direction": direction, "level": last_h[1],
                     "break_index": i, "break_time": candle["time"],
                     "bos_index": impulse, "bos_level": data[impulse]["low"]}
            bias, used_h = direction, last_h[0]
        if last_l and last_l[0] > used_l and i > last_l[0] + RIGHT and candle["close"] < last_l[1]:
            direction = "BAJISTA"
            kind = "CHoCH" if bias == "ALCISTA" else "BOS"
            start = max(0, last_l[0] - RIGHT)
            impulse = max(range(start, last_l[0] + 1), key=lambda x: data[x]["high"])
            event = {"type": kind, "direction": direction, "level": last_l[1],
                     "break_index": i, "break_time": candle["time"],
                     "bos_index": impulse, "bos_level": data[impulse]["high"]}
            bias, used_l = direction, last_l[0]
    return {"bias": bias, "event": event}

def draw(data, state, label, interval):
    # Diseño 3:4 despejado: encabezado compacto, gráfico amplio y escala derecha legible.
    view = data[-CANDLES:]
    offset = len(data) - len(view)
    fig = plt.figure(figsize=(9, 12), facecolor="#050b13")
    ax = fig.add_axes([.07, .105, .78, .665])
    ax.set_facecolor("#07131f")

    fig.text(.48, .955, "BTC/USDT", ha="center", va="center",
             color="white", fontsize=31, weight="bold")
    fig.text(.48, .915, "ANÁLISIS DE ESTRUCTURA", ha="center", va="center",
             color="#d9f3ff", fontsize=19, weight="bold")

    bias = state["bias"]
    bias_color = "#00e676" if bias == "ALCISTA" else "#ff4055" if bias == "BAJISTA" else "#ffd43b"
    fig.text(.48, .865, bias, ha="center", va="center", color=bias_color,
             fontsize=27, weight="bold",
             bbox=dict(boxstyle="round,pad=.32", fc="#101b2b", ec=bias_color, lw=2))
    fig.text(.48, .815, f"TEMPORALIDAD {label}", ha="center", va="center",
             color="#8feaff", fontsize=17, weight="bold")
    fig.text(.48, .775, f"BTC-USDT  |  VELAS CERRADAS DE {interval.upper()}",
             ha="center", va="center", color="#c8dce8", fontsize=13, weight="bold")

    price = data[-1]["close"]
    for j, candle in enumerate(view):
        up = candle["close"] >= candle["open"]
        candle_color = "#00df82" if up else "#ff4055"
        ax.vlines(j, candle["low"], candle["high"], color=candle_color, lw=1.25, zorder=2)
        ax.add_patch(Rectangle((j-.31, min(candle["open"], candle["close"])), .62,
                     max(abs(candle["close"]-candle["open"]), price*.00001),
                     facecolor=candle_color, edgecolor=candle_color, linewidth=.5, zorder=3))

    ev = state["event"]
    if ev:
        bx = ev["break_index"] - offset
        if 0 <= bx < len(view):
            # CHoCH: segmento corto, etiqueta en recuadro y separada de las velas.
            ch_color = "#e879f9"
            ch_y = ev["level"]
            ax.plot([max(0, bx-7), bx], [ch_y, ch_y], color=ch_color, lw=2.3, zorder=4)
            ax.annotate("CHoCH", xy=(max(0, bx-7), ch_y), xytext=(0, 11),
                        textcoords="offset points", color=ch_color, fontsize=13,
                        weight="bold", ha="left", va="bottom",
                        bbox=dict(boxstyle="round,pad=.22", fc="#101b2b",
                                  ec=ch_color, alpha=.98, lw=1.2), zorder=6)

        sx = max(0, ev["bos_index"] - offset)
        bos_color = "#00dfb0" if ev["direction"] == "ALCISTA" else "#ff5268"
        bos_y = ev["bos_level"]
        # BOS/invalidation: línea continua hasta el borde del área del gráfico.
        ax.plot([sx, len(view)-.1], [bos_y, bos_y], color=bos_color, lw=2.6, zorder=4)
        ax.annotate("BOS", xy=(len(view)-3, bos_y), xytext=(0, 9),
                    textcoords="offset points", color=bos_color, fontsize=14,
                    weight="bold", ha="right", va="bottom",
                    bbox=dict(boxstyle="round,pad=.2", fc="#101b2b",
                              ec=bos_color, alpha=.98, lw=1.1), zorder=6)

    ax.axhline(price, color="#d8e5ef", lw=.8, alpha=.5, ls=":")
    ax.set_xlim(-1, len(view))
    ax.margins(y=.09)
    ax.grid(alpha=.13, color="#9cc5dc", linewidth=.8)
    ax.tick_params(axis="x", bottom=False, labelbottom=False)
    ax.tick_params(axis="y", colors="#e1edf5", labelsize=12, pad=8,
                   left=False, right=True, labelleft=False, labelright=True)
    ax.yaxis.tick_right()
    ax.yaxis.set_major_locator(plt.MaxNLocator(nbins=7))
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, pos: f"{v:,.0f}"))
    for spine in ax.spines.values():
        spine.set_color("#168fc0")
        spine.set_linewidth(1.2)

    # Valor BOS en una banda lateral propia: no se fuerza un tick extra que comprima la escala.
    if ev:
        ax.annotate(f"{ev['bos_level']:,.2f}",
                    xy=(1.0, ev["bos_level"]), xycoords=("axes fraction", "data"),
                    xytext=(13, 0), textcoords="offset points",
                    ha="left", va="center", color=bos_color, fontsize=12,
                    weight="bold", clip_on=False,
                    bbox=dict(boxstyle="round,pad=.28", fc="#101b2b",
                              ec=bos_color, lw=1.3, alpha=.99),
                    arrowprops=dict(arrowstyle="-", color=bos_color, lw=1.4))

    stamp = datetime.now(TZ).strftime("%d/%m/%Y  %H:%M:%S (UTC-3)")
    fig.text(.5, .055, stamp, ha="center", va="center",
             color="#b5c9d7", fontsize=12)
    fig.text(.5, .027, "ANÁLISIS INFORMATIVO  ·  NO EJECUTA OPERACIONES",
             ha="center", va="center", color="#829aaa", fontsize=9, weight="bold")

    filename = f"parfan_btc_{label.lower()}.png"
    fig.savefig(filename, dpi=180, facecolor=fig.get_facecolor())
    plt.close(fig)
    return filename

def send_photo(filename, caption):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        raise RuntimeError("Faltan TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID")
    boundary = "----ParfanBTCBoundary"
    body = bytearray()
    for key, value in {"chat_id": chat, "caption": caption}.items():
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode())
    with open(filename, "rb") as f: photo = f.read()
    body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{filename}\"\r\nContent-Type: image/png\r\n\r\n".encode())
    body.extend(photo)
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendPhoto", data=bytes(body),
             headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=25) as response:
        result = json.loads(response.read().decode())
    if not result.get("ok"): raise RuntimeError(f"Telegram: {result}")

def process(interval, config, forced):
    label = config["label"]
    data = fetch(interval, config["ms"])
    state = analyze(data)
    state_file = f"parfan_{label.lower()}_state.json"
    try:
        with open(state_file, encoding="utf-8") as f: old = json.load(f)
    except (OSError, json.JSONDecodeError):
        old = {}
    ev = state["event"]
    event_key = f"{ev['type']}:{ev['direction']}:{ev['break_time']}" if ev else None
    changed = (event_key is not None and event_key != old.get("event_key")) or state["bias"] != old.get("bias")
    if changed or forced:
        filename = draw(data, state, label, interval)
        if forced:
            caption = f"PARFAN BTC {label} · PRUEBA DE IMAGEN\n{state['bias']} · Precio: {data[-1]['close']:,.2f}"
        else:
            caption = (f"PARFAN BTC {label} · {ev['type']} {ev['direction']}\n"
                       f"Precio: {data[-1]['close']:,.2f}\nNivel CHoCH: {ev['level']:,.2f}\n"
                       f"BOS / invalidación: {ev['bos_level']:,.2f}")
        send_photo(filename, caption)
        print(f"{label}: imagen enviada a Telegram.")
    else:
        print(f"{label}: sin evento estructural nuevo.")
    with open(state_file, "w", encoding="utf-8") as f:
        json.dump({"bias": state["bias"], "event_key": event_key or old.get("event_key")}, f, indent=2)

def main():
    forced = os.environ.get("FORCE_TELEGRAM_TEST", "").lower() == "true"
    for interval, config in TIMEFRAMES.items():
        try:
            process(interval, config, forced)
        except Exception as exc:
            print(f"ERROR {config['label']}: {exc}")
            raise

if __name__ == "__main__":
    main()
