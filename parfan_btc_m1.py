# -*- coding: utf-8 -*-
"""Parfan BTC M1/M5/M15: análisis estructural BOS/CHoCH. Solo alertas; no opera."""
import json, os, time, urllib.parse, urllib.request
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
H1_CANDLES = 200
TIMEFRAMES = {"1m": {"label": "M1", "ms": 60_000, "limit": 250}, "5m": {"label": "M5", "ms": 300_000, "limit": 250}, "15m": {"label": "M15", "ms": 900_000, "limit": 250}, "1h": {"label": "H1", "ms": 3_600_000, "limit": 1000}}

def fetch(interval, interval_ms, limit=250):
    q = urllib.parse.urlencode({"symbol": SYMBOL, "interval": interval, "limit": limit})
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
    if len(data) < min(80, limit):
        raise RuntimeError(f"Velas cerradas insuficientes en {interval}: {len(data)}")
    if interval == "1h" and len(data) < 999:
        raise RuntimeError(f"H1 requiere al menos 999 velas cerradas; BingX devolvió {len(data)}")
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
    # M1/M5 mantienen el analizador actual de evento reciente.
    highs, lows = pivots(data)
    bias, event = 'LATERAL', None
    used_h = used_l = -1
    last_h = last_l = None
    for i, candle in enumerate(data):
        hs = [p for p in highs if p[0] + RIGHT <= i]
        ls = [p for p in lows if p[0] + RIGHT <= i]
        if hs: last_h = hs[-1]
        if ls: last_l = ls[-1]
        if event and not event.get('invalidated', False):
            if event['direction'] == 'ALCISTA' and candle['close'] < event['bos_level']:
                event['invalidated'] = True
                bias = 'LATERAL'
            elif event['direction'] == 'BAJISTA' and candle['close'] > event['bos_level']:
                event['invalidated'] = True
                bias = 'LATERAL'
        if last_h and last_h[0] > used_h and i > last_h[0] + RIGHT and candle['close'] > last_h[1]:
            direction = 'ALCISTA'
            kind = 'CHoCH' if event and event['direction'] == 'BAJISTA' else 'BOS'
            start_i = max(0, last_h[0] - RIGHT)
            impulse = min(range(start_i, last_h[0] + 1), key=lambda x: data[x]['low'])
            event = {'type': kind, 'direction': direction, 'level': last_h[1], 'break_index': i,
                     'break_time': candle['time'], 'bos_index': impulse, 'bos_level': data[impulse]['low']}
            bias, used_h = direction, last_h[0]
        if last_l and last_l[0] > used_l and i > last_l[0] + RIGHT and candle['close'] < last_l[1]:
            direction = 'BAJISTA'
            kind = 'CHoCH' if event and event['direction'] == 'ALCISTA' else 'BOS'
            start_i = max(0, last_l[0] - RIGHT)
            impulse = max(range(start_i, last_l[0] + 1), key=lambda x: data[x]['high'])
            event = {'type': kind, 'direction': direction, 'level': last_l[1], 'break_index': i,
                     'break_time': candle['time'], 'bos_index': impulse, 'bos_level': data[impulse]['high']}
            bias, used_l = direction, last_l[0]
    return {'bias': bias, 'event': event}

def analyze_m15(data):
    # Secuencia histórica M15: clasifica cada ruptura confirmada por cierre.
    highs, lows = pivots(data)
    events = []
    bias = 'LATERAL'
    used_h = used_l = -1
    last_h = last_l = None
    for i, candle in enumerate(data):
        hs = [p for p in highs if p[0] + RIGHT <= i]
        ls = [p for p in lows if p[0] + RIGHT <= i]
        if hs: last_h = hs[-1]
        if ls: last_l = ls[-1]
        broke_high = last_h and last_h[0] > used_h and i > last_h[0] + RIGHT and candle['close'] > last_h[1]
        broke_low = last_l and last_l[0] > used_l and i > last_l[0] + RIGHT and candle['close'] < last_l[1]
        if broke_high and (not broke_low or candle['close'] >= candle['open']):
            direction = 'ALCISTA'
            kind = 'CHoCH' if bias == 'BAJISTA' else 'BOS'
            events.append({'type': kind, 'direction': direction, 'level': last_h[1],
                           'pivot_index': last_h[0], 'break_index': i, 'break_time': candle['time']})
            bias, used_h = direction, last_h[0]
        elif broke_low:
            direction = 'BAJISTA'
            kind = 'CHoCH' if bias == 'ALCISTA' else 'BOS'
            events.append({'type': kind, 'direction': direction, 'level': last_l[1],
                           'pivot_index': last_l[0], 'break_index': i, 'break_time': candle['time']})
            bias, used_l = direction, last_l[0]
    return {'bias': bias, 'event': events[-1] if events else None, 'events': events}

def analyze_h1(data):
    """H1: estructura por swings confirmados. Tendencia por HH/HL o LH/LL."""
    h1_left = h1_right = 3
    highs, lows = [], []
    for i in range(h1_left, len(data)-h1_right):
        hi, lo = data[i]["high"], data[i]["low"]
        if all(hi > data[j]["high"] for j in range(i-h1_left, i+h1_right+1) if j != i):
            highs.append((i, hi))
        if all(lo < data[j]["low"] for j in range(i-h1_left, i+h1_right+1) if j != i):
            lows.append((i, lo))

    # Solo swings confirmados antes del cierre de la última vela.
    highs = [p for p in highs if p[0] + h1_right < len(data)]
    lows = [p for p in lows if p[0] + h1_right < len(data)]
    if len(highs) < 2 or len(lows) < 2:
        raise RuntimeError("H1: swings confirmados insuficientes para clasificar estructura")

    hh = highs[-1][1] > highs[-2][1]
    hl = lows[-1][1] > lows[-2][1]
    lh = highs[-1][1] < highs[-2][1]
    ll = lows[-1][1] < lows[-2][1]
    if hh and hl:
        bias = "ALCISTA"
    elif lh and ll:
        bias = "BAJISTA"
    else:
        # Estructura mixta: resolver con el último quiebre confirmado de swing.
        last_high = highs[-1]
        last_low = lows[-1]
        close = data[-1]["close"]
        if close > last_high[1]:
            bias = "ALCISTA"
        elif close < last_low[1]:
            bias = "BAJISTA"
        else:
            bias = "ALCISTA" if last_low[1] > lows[-2][1] else "BAJISTA"

    # Reconstruir rupturas por cierre dentro de las 200 velas. Los eventos
    # conservan el nivel exacto del swing roto, no el extremo de una vela vecina.
    events = []
    active_high = active_low = None
    used_high, used_low = set(), set()
    trend = None
    for i, candle in enumerate(data):
        confirmed = i - h1_right
        for p in highs:
            if p[0] == confirmed: active_high = p
        for p in lows:
            if p[0] == confirmed: active_low = p
        up = active_high and active_high[0] not in used_high and candle["close"] > active_high[1]
        down = active_low and active_low[0] not in used_low and candle["close"] < active_low[1]
        if up and (not down or candle["close"] >= candle["open"]):
            direction = "ALCISTA"
            kind = "CHoCH" if trend == "BAJISTA" else "BOS"
            events.append({"type":kind,"direction":direction,"level":active_high[1],
                           "pivot_index":active_high[0],"break_index":i,"break_time":candle["time"]})
            used_high.add(active_high[0]); trend = direction
        elif down:
            direction = "BAJISTA"
            kind = "CHoCH" if trend == "ALCISTA" else "BOS"
            events.append({"type":kind,"direction":direction,"level":active_low[1],
                           "pivot_index":active_low[0],"break_index":i,"break_time":candle["time"]})
            used_low.add(active_low[0]); trend = direction

    # Seleccionar marcas coherentes con el sesgo estructural actual:
    # BOS es el último quiebre a favor; CHoCH el último quiebre contrario
    # que inició/cambió la estructura vigente.
    same = [e for e in events if e["direction"] == bias]
    opposite = [e for e in events if e["direction"] != bias]
    last_bos = next((e for e in reversed(same) if e["type"] == "BOS"), None)
    last_choch = next((e for e in reversed(opposite) if e["type"] == "CHoCH"), None)
    if last_choch is None:
        # Si no hubo reversión dentro de la ventana, mostrar el último cambio
        # estructural a favor como CHoCH solo si fue el primer quiebre de tendencia.
        last_choch = next((e for e in reversed(same) if e["type"] == "CHoCH"), None)

    price = data[-1]["close"]
    if bias == "ALCISTA":
        candidates = [p for p in highs if p[1] > price]
        target = min(candidates, key=lambda p:p[1]) if candidates else None
    else:
        candidates = [p for p in lows if p[1] < price]
        target = max(candidates, key=lambda p:p[1]) if candidates else None

    return {"bias":bias,"event":events[-1] if events else None,"events":events,
            "last_bos":last_bos,"last_choch":last_choch,"target":target}

def draw(data, state, label, interval):
    # Estética inspirada en TradingView móvil: fondo negro, velas finas cyan/rojo,
    # escala derecha amplia y niveles estructurales discretos y legibles.
    visible_count = H1_CANDLES if interval == '1h' else CANDLES
    view = data[-visible_count:]
    offset = len(data) - len(view)
    fig = plt.figure(figsize=(9, 16), facecolor="#000000")
    ax = fig.add_axes([.045, .105, .79, .79])
    ax.set_facecolor("#050505")

    bias = state["bias"]
    bias_color = "#00d7a0" if bias == "ALCISTA" else "#ff5368" if bias == "BAJISTA" else "#d6b64c"
    fig.text(.045, .965, "BTC/USDT  ·  PERPETUAL", ha="left", va="center",
             color="#e8e8e8", fontsize=18, weight="bold")
    fig.text(.045, .928, f"{label}  |  ESTRUCTURA {bias}",
             ha="left", va="center", color=bias_color, fontsize=18, weight="bold",
             bbox=dict(boxstyle="round,pad=.42", fc="#101010",
                       ec=bias_color, lw=1.8))
    fig.text(.955, .965, "PARFAN", ha="right", va="center",
             color="#7f929d", fontsize=11, weight="bold")

    # Velas de contorno fino, similares al estilo de velas de TradingView.
    for j, candle in enumerate(view):
        up = candle["close"] >= candle["open"]
        c = "#26c6da" if up else "#ff6675"
        ax.vlines(j, candle["low"], candle["high"], color=c, lw=1.0, zorder=3)
        bottom = min(candle["open"], candle["close"])
        height = max(abs(candle["close"]-candle["open"]), data[-1]["close"]*.000006)
        ax.add_patch(Rectangle((j-.27, bottom), .54, height,
                     facecolor="#050505", edgecolor=c, linewidth=1.0, zorder=4))

    ev = state['event']
    if interval == '1h':
        # H1: dibujar siempre el último BOS y el último CHoCH calculados sobre
        # todo el histórico, aunque el pivote haya quedado fuera de las 90 velas visibles.
        for item, tag in (
            (state.get("last_bos"), "BOS"),
            (state.get("last_choch"), "CHoCH")
        ):
            if not item:
                continue
            level = item["level"]
            pivot = item["pivot_index"] - offset
            brk = item["break_index"] - offset
            # BOS se prolonga hasta la escala derecha; CHoCH une el pivote
            # con la vela que confirmó la ruptura, como en la referencia.
            x0 = max(0, pivot) if pivot < len(view) else 0
            if tag == "BOS":
                x1 = len(view) - 1
            else:
                x1 = min(len(view) - 1, brk)
                if brk < 0:
                    x0, x1 = 0, min(len(view) - 1, 12)
                elif pivot < 0:
                    x0 = max(0, x1 - 12)
                if x1 <= x0:
                    x0 = max(0, x1 - 1)
            color = "#26c6da"
            ax.plot([x0, x1], [level, level], color=color, lw=2.0, zorder=6)
            direction = item["direction"]
            label_x = x1 if tag == "CHoCH" else len(view) - 1
            ax.annotate(f"{tag} {level:,.1f}",
                        xy=(label_x, level), xytext=(-4, 7 if tag == "BOS" else 7),
                        textcoords="offset points", color=color, fontsize=11,
                        weight="bold", ha="right", va="bottom",
                        bbox=dict(fc="#050505", ec="none", alpha=.96, pad=1.5),
                        zorder=8)
        target = state.get("target")
        if target:
            level = target[1]
            ax.axhline(level, color="#8d9cff", lw=1.1, ls=(0, (2, 4)), alpha=.9, zorder=4)
            ax.annotate(("RESISTENCIA " if bias == "ALCISTA" else "SOPORTE ") + f"{level:,.1f}",
                        xy=(len(view)-1, level), xytext=(-5, 5),
                        textcoords="offset points", color="#aab7ff", fontsize=9,
                        ha="right", va="bottom",
                        bbox=dict(fc="#050505", ec="none", alpha=.9, pad=1), zorder=7)
    elif interval == '15m':
        # M15: mostrar solamente el CHoCH y el BOS más recientes.
        events = state.get('events', [])
        latest_by_type = {}
        for item in events:
            latest_by_type[item['type']] = item
        selected = [latest_by_type[k] for k in ('CHoCH', 'BOS') if k in latest_by_type]
        for item in selected:
            px = item['pivot_index'] - offset
            bx = item['break_index'] - offset
            if bx < 0 or px >= len(view):
                continue
            x0 = max(0, px)
            x1 = min(len(view)-1, bx)
            color = '#65d98b' if item['type'] == 'CHoCH' else '#ff6675'
            ax.plot([x0, x1], [item['level'], item['level']], color=color, lw=1.8, zorder=5)
            ax.annotate(item['type'], xy=(x1, item['level']), xytext=(-2, 6),
                        textcoords='offset points', color=color, fontsize=12,
                        weight='bold', ha='right', va='bottom',
                        bbox=dict(fc='#050505', ec='none', alpha=.94, pad=1.2), zorder=7)
    elif ev:
        bos_color = '#ff6675' if ev['direction'] == 'BAJISTA' else '#26c6da'
        ch_color = '#65d98b' if ev['direction'] == 'BAJISTA' else '#ff9b55'
        bx = ev['break_index'] - offset
        if 0 <= bx < len(view):
            ch_y = ev['level']
            x0 = max(0, bx-9)
            ax.plot([x0, bx], [ch_y, ch_y], color=ch_color, lw=1.5, zorder=5)
            ax.annotate('CHoCH', xy=(x0, ch_y), xytext=(2, 5),
                        textcoords='offset points', color=ch_color, fontsize=11,
                        weight='bold', ha='left', va='bottom',
                        bbox=dict(fc='#050505', ec='none', alpha=.9, pad=1), zorder=7)
        sx = max(0, ev['bos_index'] - offset)
        bos_y = ev['bos_level']
        ax.plot([sx, len(view)-.1], [bos_y, bos_y], color=bos_color, lw=1.6, zorder=5)
        ax.annotate('BOS', xy=(len(view)-1, bos_y), xytext=(-3, 5),
                    textcoords='offset points', color=bos_color, fontsize=11,
                    weight='bold', ha='right', va='bottom',
                    bbox=dict(fc='#050505', ec='none', alpha=.92, pad=1), zorder=7)
    # Línea de precio actual sutil, sin etiqueta flotante sobre las velas.
    ax.axhline(data[-1]["close"], color="#d0d0d0", lw=.65, alpha=.55, ls=(0, (2, 3)))
    ax.set_xlim(-1, len(view))
    ax.margins(y=.08)
    ax.grid(True, which="major", axis="both", color="#555555", alpha=.48, linewidth=.65)
    ax.tick_params(axis="y", colors="#d8d8d8", labelsize=17, pad=12,
                   left=False, right=True, labelleft=False, labelright=True, length=0)
    ax.yaxis.tick_right()
    ax.yaxis.set_major_locator(plt.MaxNLocator(nbins=11))
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v, pos: f"{v:,.1f}"))
    # Eje temporal inferior como en TradingView.
    ticks = list(range(0, len(view), max(1, len(view)//5)))
    ax.set_xticks(ticks)
    ax.set_xticklabels([datetime.fromtimestamp(view[i]["time"]/1000, TZ).strftime("%H:%M")
                        for i in ticks], color="#bdbdbd", fontsize=11)
    ax.tick_params(axis="x", colors="#bdbdbd", labelsize=11, pad=9, length=0)
    for side in ("top", "left", "bottom"):
        ax.spines[side].set_visible(False)
    ax.spines["right"].set_color("#777777")
    ax.spines["right"].set_linewidth(.8)

    # El precio exacto del BOS queda destacado junto a la escala, sin apretar los ticks.
    if ev and interval not in ('15m', '1h'):
        ax.annotate(f"{ev['bos_level']:,.1f}",
                    xy=(1.0, ev["bos_level"]), xycoords=("axes fraction", "data"),
                    xytext=(12, 0), textcoords="offset points",
                    ha="left", va="center", color="#071018", fontsize=13,
                    weight="bold", clip_on=False,
                    bbox=dict(boxstyle="square,pad=.38", fc=bos_color,
                              ec=bos_color, lw=.8, alpha=1),
                    annotation_clip=False)

    stamp = datetime.now(TZ).strftime("%d/%m/%Y  %H:%M:%S  UTC-3")
    fig.text(.045, .065, stamp, ha="left", va="center",
             color="#9a9a9a", fontsize=10)
    fig.text(.955, .065, "PARFAN BTC", ha="right", va="center",
             color="#9a9a9a", fontsize=10, weight="bold")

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
    data = fetch(interval, config["ms"], config.get("limit", 250))
    if interval == "1h":
        # Para H1, detectar y dibujar BOS/CHoCH dentro de la misma ventana
        # estructural de las últimas 200 velas cerradas.
        data = data[-H1_CANDLES:]
        state = analyze_h1(data)
    elif interval == '15m': state = analyze_m15(data)
    else: state = analyze(data)
    state_file = f"parfan_{label.lower()}_state.json"
    try:
        with open(state_file, encoding="utf-8") as f: old = json.load(f)
    except (OSError, json.JSONDecodeError):
        old = {}
    ev = state.get("event")
    if interval == "1h":
        bos = state.get("last_bos")
        choch = state.get("last_choch")
        event_key = f"H1:{state['bias']}:{bos.get('break_time') if bos else '-'}:{choch.get('break_time') if choch else '-'}"
    else:
        event_key = f"{ev['type']}:{ev['direction']}:{ev['break_time']}" if ev else None
    changed = (event_key is not None and event_key != old.get("event_key")) or state["bias"] != old.get("bias")
    if changed or forced:
        filename = draw(data, state, label, interval)
        if forced:
            caption = f"PARFAN BTC {label} · PRUEBA DE IMAGEN\n{state['bias']} · Precio: {data[-1]['close']:,.2f}"
        elif interval == "1h":
            target = state.get("target")
            target_line = f"Próximo nivel: {target[1]:,.2f}" if target else "Próximo nivel: no identificado"
            caption = (f"PARFAN BTC H1 · ESTRUCTURA {state['bias']} · últimas 200 velas\n"
                       f"Precio: {data[-1]['close']:,.2f}\n{target_line}")
        elif interval == '15m':
            caption = (f"PARFAN BTC {label} · ESTRUCTURA {state['bias']}\n"
                       f"Precio: {data[-1]['close']:,.2f}\n"
                       f"Último evento: {ev['type']} {ev['direction']} · Nivel: {ev['level']:,.2f}")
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
        time.sleep(4)

if __name__ == "__main__":
    main()
