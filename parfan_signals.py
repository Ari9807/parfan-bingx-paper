import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from io import BytesIO

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

# PARFAN TRADING ENGINE — SOLO ALERTAS, SIN EJECUCION DE ORDENES
SYMBOLS = ["BTC-USDT", "ETH-USDT", "XRP-USDT"]
BASE_URL = "https://open-api.bingx.com"
KLINES_PATH = "/openApi/swap/v3/quote/klines"
STATE_FILE = "signals_state.json"

RSI_PERIOD = 14
OVERSOLD = 20.0
OVERBOUGHT = 80.0
EMA_FAST = 8
EMA_SLOW = 13
EXTREME_LOOKBACK_1M = 30
EXTREME_PERCENT = 0.20
RECENT_CROSS_CANDLES = 5
ATR_PERIOD = 14
ATR_STOP_MULTIPLIER = 1.5
TP1_R = 1.5
TP2_R = 2.0
LOCAL_TZ = timezone(timedelta(hours=-3))


def http_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "ParfanTradingEngine/1.0"})
    with urllib.request.urlopen(req, timeout=25) as response:
        result = json.loads(response.read().decode("utf-8"))
    if result.get("code") != 0:
        raise RuntimeError(f"BingX {result.get('code')}: {result.get('msg', 'error')}")
    return result.get("data", [])


def get_candles(symbol, interval, limit=250):
    query = urllib.parse.urlencode({"symbol": symbol, "interval": interval, "limit": limit})
    rows = http_json(f"{BASE_URL}{KLINES_PATH}?{query}")
    if not rows:
        raise RuntimeError(f"Sin velas para {symbol} {interval}")

    candles = []
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    for row in rows:
        # Swap v3 suele devolver objetos OHLCV; admite también filas tipo array.
        if isinstance(row, dict):
            t = int(row.get("time", row.get("openTime", 0)))
            o, h, l, c = (float(row[k]) for k in ("open", "high", "low", "close"))
            v = float(row.get("volume", 0))
            close_time = t + {"1m": 60000, "5m": 300000, "1h": 3600000}[interval] - 1
        else:
            t, o, h, l, c, v = int(row[0]), *map(float, row[1:6])
            close_time = int(row[6]) if len(row) > 6 else t + {"1m": 60000, "5m": 300000, "1h": 3600000}[interval] - 1
        if close_time < now_ms:
            candles.append({"time": t, "open": o, "high": h, "low": l, "close": c, "volume": v})
    candles.sort(key=lambda x: x["time"])
    # Deduplicar por timestamp
    unique = {c["time"]: c for c in candles}
    candles = list(unique.values())
    if len(candles) < 60:
        raise RuntimeError(f"Velas cerradas insuficientes: {symbol} {interval}")
    return candles


def ema(values, period):
    alpha = 2.0 / (period + 1.0)
    out = [None] * (period - 1)
    seed = sum(values[:period]) / period
    out.append(seed)
    for value in values[period:]:
        seed = alpha * value + (1 - alpha) * seed
        out.append(seed)
    return out


def rsi_wilder(values, period=14):
    changes = [values[i] - values[i - 1] for i in range(1, len(values))]
    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    out = [None] * period

    def val(g, loss):
        if loss == 0:
            return 100.0
        if g == 0:
            return 0.0
        return 100.0 - 100.0 / (1.0 + g / loss)

    out.append(val(avg_gain, avg_loss))
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        out.append(val(avg_gain, avg_loss))
    return out


def atr(candles, period=14):
    trs = []
    for i, c in enumerate(candles):
        if i == 0:
            trs.append(c["high"] - c["low"])
        else:
            prev = candles[i - 1]["close"]
            trs.append(max(c["high"] - c["low"], abs(c["high"] - prev), abs(c["low"] - prev)))
    if len(trs) < period:
        return None
    value = sum(trs[:period]) / period
    for tr in trs[period:]:
        value = (value * (period - 1) + tr) / period
    return value


def detect_extreme_cross(candles):
    closes = [c["close"] for c in candles]
    fast = ema(closes, EMA_FAST)
    slow = ema(closes, EMA_SLOW)
    start = max(1, len(candles) - RECENT_CROSS_CANDLES)
    recent = candles[-EXTREME_LOOKBACK_1M:]
    range_low = min(c["low"] for c in recent)
    range_high = max(c["high"] for c in recent)
    span = range_high - range_low
    if span <= 0:
        return None

    for i in range(len(candles) - 1, start - 1, -1):
        if fast[i - 1] is None or slow[i - 1] is None:
            continue
        bullish = fast[i - 1] <= slow[i - 1] and fast[i] > slow[i]
        bearish = fast[i - 1] >= slow[i - 1] and fast[i] < slow[i]
        close = candles[i]["close"]
        position = (close - range_low) / span
        if bullish and position <= EXTREME_PERCENT:
            return {"side": "LONG", "index": i, "fast": fast[i], "slow": slow[i],
                    "range_low": range_low, "range_high": range_high, "position": position}
        if bearish and position >= 1.0 - EXTREME_PERCENT:
            return {"side": "SHORT", "index": i, "fast": fast[i], "slow": slow[i],
                    "range_low": range_low, "range_high": range_high, "position": position}
    return None


def make_signal_chart(symbol, side, candles, entry, sl, tp1, tp2, rsi1h, rsi5m, cross):
    view = candles[-70:]
    fig = plt.figure(figsize=(12, 8), facecolor="#101418")
    ax = fig.add_axes([0.08, 0.25, 0.88, 0.65], facecolor="#101418")
    axv = fig.add_axes([0.08, 0.10, 0.88, 0.11], facecolor="#101418", sharex=ax)

    closes = [c["close"] for c in view]
    e8, e13 = ema([c["close"] for c in candles], 8), ema([c["close"] for c in candles], 13)
    offset = len(candles) - len(view)
    for i, c in enumerate(view):
        color = "#20c878" if c["close"] >= c["open"] else "#ef5350"
        ax.vlines(i, c["low"], c["high"], color=color, linewidth=1.2)
        bottom = min(c["open"], c["close"])
        height = max(abs(c["close"] - c["open"]), entry * 0.00002)
        ax.add_patch(Rectangle((i - 0.30, bottom), 0.60, height, color=color, alpha=0.9))
        axv.bar(i, c["volume"], color=color, width=0.65, alpha=0.65)
    ax.plot(range(len(view)), e8[offset:], color="#f4c542", linewidth=1.3, label="EMA 8")
    ax.plot(range(len(view)), e13[offset:], color="#55b8ff", linewidth=1.3, label="EMA 13")
    levels = [(entry, "#ffffff", "ENTRADA"), (sl, "#ef5350", "STOP"), (tp1, "#20c878", "TP1"), (tp2, "#20c878", "TP2")]
    for price, color, label in levels:
        ax.axhline(price, color=color, linestyle="--", linewidth=1.0, alpha=0.9)
        ax.text(len(view) - 1, price, f" {label} {price:.6g}", color=color, fontsize=8, va="bottom")
    ax.set_title(f"PARFAN TRADING ENGINE  |  {symbol}  |  {side}", color="white", fontsize=16, weight="bold", pad=14)
    ax.text(0.01, 0.97, f"RSI 1H: {rsi1h:.1f}   RSI 5M: {rsi5m:.1f}   EMA 8/13 confirmadas en extremo",
            transform=ax.transAxes, color="#cbd5e1", fontsize=9, va="top")
    ax.tick_params(colors="#cbd5e1")
    axv.tick_params(colors="#cbd5e1")
    for axis in (ax, axv):
        for spine in axis.spines.values():
            spine.set_color("#475569")
        axis.grid(True, color="#334155", alpha=0.35)
    ax.legend(loc="upper left", facecolor="#101418", labelcolor="white", fontsize=8)
    buf = BytesIO()
    fig.savefig(buf, format="png", dpi=130, facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


def telegram_photo(caption, image_bytes):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()
    boundary = "----ParfanBoundary2026"
    body = bytearray()
    for name, value in (("chat_id", chat_id), ("caption", caption)):
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
    body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"parfan_signal.png\"\r\nContent-Type: image/png\r\n\r\n".encode())
    body.extend(image_bytes)
    body.extend(f"\r\n--{boundary}--\r\n".encode())
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )
    with urllib.request.urlopen(req, timeout=40) as response:
        result = json.loads(response.read().decode())
    if not result.get("ok"):
        raise RuntimeError(f"Telegram sendPhoto: {result}")


def telegram_message(message):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()
    data = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
    with urllib.request.urlopen(req, timeout=30) as response:
        result = json.loads(response.read().decode())
    if not result.get("ok"):
        raise RuntimeError(f"Telegram sendMessage: {result}")


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def process_symbol(symbol, state):
    h1 = get_candles(symbol, "1h", 180)
    m5 = get_candles(symbol, "5m", 180)
    m1 = get_candles(symbol, "1m", 180)

    rsi1 = rsi_wilder([c["close"] for c in h1], RSI_PERIOD)[-1]
    rsi5_series = rsi_wilder([c["close"] for c in m5], RSI_PERIOD)
    rsi5 = rsi5_series[-1]
    if rsi1 is None or rsi5 is None:
        return

    # El aviso inicial se emite una vez por episodio de extremo 1H.
    if rsi1 <= OVERSOLD:
        side = "LONG"
        setup_key = f"{symbol}_LONG"
    elif rsi1 >= OVERBOUGHT:
        side = "SHORT"
        setup_key = f"{symbol}_SHORT"
    else:
        state.pop(f"{symbol}_LONG", None)
        state.pop(f"{symbol}_SHORT", None)
        return

    setup_id = str(h1[-1]["time"])
    if state.get(setup_key) != setup_id:
        label = "SOBREVENTA" if side == "LONG" else "SOBRECOMPRA"
        telegram_message(
            f"PARFAN | AVISO 1H\n{symbol}\n{label} RSI 14: {rsi1:.2f}\n"
            f"Precio: {h1[-1]['close']:.8g} USDT\n"
            "Esperando confirmación RSI 5M y cruce EMA 8/13 en 1M."
        )
        state[setup_key] = setup_id

    # La confirmación 5M debe estar en el mismo extremo.
    if side == "LONG" and rsi5 > OVERSOLD:
        return
    if side == "SHORT" and rsi5 < OVERBOUGHT:
        return

    cross = detect_extreme_cross(m1)
    if not cross or cross["side"] != side:
        return

    # No repetir una señal para el mismo cruce de 1M.
    cross_time = str(m1[cross["index"]]["time"])
    signal_key = f"{symbol}_{side}_entry"
    if state.get(signal_key) == cross_time:
        return

    entry = m1[-1]["close"]
    current_atr = atr(m1, ATR_PERIOD)
    if current_atr is None or current_atr <= 0:
        return

    risk = current_atr * ATR_STOP_MULTIPLIER
    if side == "LONG":
        sl, tp1, tp2 = entry - risk, entry + risk * TP1_R, entry + risk * TP2_R
    else:
        sl, tp1, tp2 = entry + risk, entry - risk * TP1_R, entry - risk * TP2_R

    chart = make_signal_chart(symbol, side, m1, entry, sl, tp1, tp2, rsi1, rsi5, cross)
    local_time = datetime.now(LOCAL_TZ).strftime("%d/%m/%Y %H:%M ART")
    caption = (
        f"PARFAN | ENTRADA {side}\n{symbol} PERPETUAL FUTURES\n"
        f"Entrada: {entry:.8g}\nSL: {sl:.8g}\nTP1: {tp1:.8g} | TP2: {tp2:.8g}\n"
        f"RSI 1H: {rsi1:.1f} | RSI 5M: {rsi5:.1f}\n"
        f"EMA 8/13 1M en extremo | {local_time}\n"
        "Solo señal informativa. No se ejecutan órdenes."
    )
    telegram_photo(caption, chart)
    state[signal_key] = cross_time
    print(f"SEÑAL {side} enviada: {symbol} @ {entry}")


def main():
    for required in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        if not os.getenv(required):
            raise RuntimeError(f"Falta el secreto {required}")
    state = load_state()
    errors = []
    for symbol in SYMBOLS:
        try:
            print(f"Analizando {symbol}...")
            process_symbol(symbol, state)
        except Exception as exc:
            errors.append(f"{symbol}: {exc}")
            print(f"ERROR {symbol}: {exc}")
    save_state(state)
    if errors:
        telegram_message("PARFAN | ERRORES DE ANALISIS\n" + "\n".join(errors))


if __name__ == "__main__":
    main()
    
