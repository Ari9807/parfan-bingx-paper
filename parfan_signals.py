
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

# PARFAN TRADING ENGINE
# SOLO ALERTAS. NO EJECUTA OPERACIONES.

SYMBOLS = ["BTC-USDT", "ETH-USDT", "XRP-USDT", "SOL-USDT", "LINK-USDT", "ADA-USDT", "AVAX-USDT"]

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
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ParfanTradingEngine/1.0"}
    )

    with urllib.request.urlopen(req, timeout=25) as response:
        result = json.loads(response.read().decode("utf-8"))

    if result.get("code") != 0:
        raise RuntimeError(
            f"BingX {result.get('code')}: "
            f"{result.get('msg', 'error')}"
        )

    return result.get("data", [])


def get_candles(symbol, interval, limit=250):
    query = urllib.parse.urlencode({
        "symbol": symbol,
        "interval": interval,
        "limit": limit
    })

    rows = http_json(
        f"{BASE_URL}{KLINES_PATH}?{query}"
    )

    if not rows:
        raise RuntimeError(
            f"Sin velas para {symbol} {interval}"
        )

    interval_ms = {
        "1m": 60000,
        "5m": 300000,
        "1h": 3600000
    }[interval]

    now_ms = int(
        datetime.now(timezone.utc).timestamp() * 1000
    )

    candles = []

    for row in rows:
        if isinstance(row, dict):
            t = int(row.get("time", row.get("openTime", 0)))

            o = float(row["open"])
            h = float(row["high"])
            l = float(row["low"])
            c = float(row["close"])
            v = float(row.get("volume", 0))

            close_time = t + interval_ms

        else:
            t = int(row[0])
            o, h, l, c, v = map(float, row[1:6])

            if len(row) > 6:
                close_time = int(row[6]) + 1
            else:
                close_time = t + interval_ms

        # Excluir siempre la vela que todavía está formándose.
        if close_time <= now_ms:
            candles.append({
                "time": t,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": v
            })

    # Orden cronológico: de la vela más antigua a la más nueva.
    candles.sort(key=lambda x: x["time"])

    unique = {
        candle["time"]: candle
        for candle in candles
    }

    candles = list(unique.values())

    if len(candles) < 60:
        raise RuntimeError(
            f"Velas cerradas insuficientes: "
            f"{symbol} {interval}"
        )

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
    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    out = [None] * period

    def calculate(gain, loss):
        if loss == 0:
            return 100.0
        if gain == 0:
            return 0.0

        return 100.0 - 100.0 / (
            1.0 + gain / loss
        )

    out.append(calculate(avg_gain, avg_loss))

    for i in range(period, len(gains)):
        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

        out.append(calculate(avg_gain, avg_loss))

    return out


def atr(candles, period=14):
    trs = []

    for i, candle in enumerate(candles):
        if i == 0:
            tr = candle["high"] - candle["low"]
        else:
            previous_close = candles[i - 1]["close"]

            tr = max(
                candle["high"] - candle["low"],
                abs(candle["high"] - previous_close),
                abs(candle["low"] - previous_close)
            )

        trs.append(tr)

    if len(trs) < period:
        return None

    value = sum(trs[:period]) / period

    for tr in trs[period:]:
        value = (
            value * (period - 1) + tr
        ) / period

    return value


def detect_extreme_cross(candles):
    closes = [
        candle["close"]
        for candle in candles
    ]

    fast = ema(closes, EMA_FAST)
    slow = ema(closes, EMA_SLOW)

    start = max(
        1,
        len(candles) - RECENT_CROSS_CANDLES
    )

    # Revisar los últimos cinco cruces posibles.
    for i in range(
        len(candles) - 1,
        start - 1,
        -1
    ):
        if i < EXTREME_LOOKBACK_1M - 1:
            continue

        if fast[i - 1] is None or slow[i - 1] is None:
            continue

        bullish = (
            fast[i - 1] <= slow[i - 1]
            and fast[i] > slow[i]
        )

        bearish = (
            fast[i - 1] >= slow[i - 1]
            and fast[i] < slow[i]
        )

        if not bullish and not bearish:
            continue

        # Rango de las 30 velas hasta el cruce.
        window = candles[
            i - EXTREME_LOOKBACK_1M + 1:i + 1
        ]

        range_low = min(
            candle["low"] for candle in window
        )

        range_high = max(
            candle["high"] for candle in window
        )

        span = range_high - range_low

        if span <= 0:
            continue

        cross_close = candles[i]["close"]

        position = (
            cross_close - range_low
        ) / span

        # LONG: cruce alcista en el 20% inferior.
        if bullish and position <= EXTREME_PERCENT:
            return {
                "side": "LONG",
                "index": i,
                "time": candles[i]["time"],
                "price": cross_close,
                "fast": fast[i],
                "slow": slow[i],
                "range_low": range_low,
                "range_high": range_high,
                "position": position
            }

        # SHORT: cruce bajista en el 20% superior.
        if bearish and position >= 1.0 - EXTREME_PERCENT:
            return {
                "side": "SHORT",
                "index": i,
                "time": candles[i]["time"],
                "price": cross_close,
                "fast": fast[i],
                "slow": slow[i],
                "range_low": range_low,
                "range_high": range_high,
                "position": position
            }

    return None


def make_signal_chart(
    symbol,
    side,
    candles,
    entry,
    sl,
    tp1,
    tp2,
    rsi1h,
    rsi5m,
    cross
):
    view = candles[-70:]

    fig = plt.figure(
        figsize=(12, 8),
        facecolor="#101418"
    )

    ax = fig.add_axes(
        [0.08, 0.25, 0.88, 0.65],
        facecolor="#101418"
    )

    axv = fig.add_axes(
        [0.08, 0.10, 0.88, 0.11],
        facecolor="#101418",
        sharex=ax
    )

    all_closes = [
        candle["close"] for candle in candles
    ]

    e8 = ema(all_closes, EMA_FAST)
    e13 = ema(all_closes, EMA_SLOW)

    offset = len(candles) - len(view)

    for i, candle in enumerate(view):
        color = (
            "#20c878"
            if candle["close"] >= candle["open"]
            else "#ef5350"
        )

        ax.vlines(
            i,
            candle["low"],
            candle["high"],
            color=color,
            linewidth=1.2
        )

        bottom = min(
            candle["open"],
            candle["close"]
        )

        height = max(
            abs(candle["close"] - candle["open"]),
            entry * 0.00002
        )

        ax.add_patch(
            Rectangle(
                (i - 0.30, bottom),
                0.60,
                height,
                color=color,
                alpha=0.9
            )
        )

        axv.bar(
            i,
            candle["volume"],
            color=color,
            width=0.65,
            alpha=0.65
        )

    ax.plot(
        range(len(view)),
        e8[offset:],
        color="#f4c542",
        linewidth=1.3,
        label="EMA 8"
    )

    ax.plot(
        range(len(view)),
        e13[offset:],
        color="#55b8ff",
        linewidth=1.3,
        label="EMA 13"
    )

    levels = [
        (entry, "#ffffff", "ENTRADA"),
        (sl, "#ef5350", "STOP"),
        (tp1, "#20c878", "TP1"),
        (tp2, "#20c878", "TP2")
    ]

    for price, color, label in levels:
        ax.axhline(
            price,
            color=color,
            linestyle="--",
            linewidth=1.0,
            alpha=0.9
        )

        ax.text(
            len(view) - 1,
            price,
            f" {label} {price:.6g}",
            color=color,
            fontsize=8,
            va="bottom"
        )

    ax.set_title(
        f"PARFAN TRADING ENGINE | {symbol} | {side}",
        color="white",
        fontsize=16,
        weight="bold",
        pad=14
    )

    ax.text(
        0.01,
        0.97,
        f"RSI 1H: {rsi1h:.1f}   "
        f"RSI 5M: {rsi5m:.1f}   "
        "EMA 8/13 confirmadas en extremo",
        transform=ax.transAxes,
        color="#cbd5e1",
        fontsize=9,
        va="top"
    )

    ax.tick_params(colors="#cbd5e1")
    axv.tick_params(colors="#cbd5e1")

    for axis in (ax, axv):
        for spine in axis.spines.values():
            spine.set_color("#475569")

        axis.grid(
            True,
            color="#334155",
            alpha=0.35
        )

    ax.legend(
        loc="upper left",
        facecolor="#101418",
        labelcolor="white",
        fontsize=8
    )

    buf = BytesIO()

    fig.savefig(
        buf,
        format="png",
        dpi=130,
        facecolor=fig.get_facecolor()
    )

    plt.close(fig)

    return buf.getvalue()


def telegram_photo(caption, image_bytes):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()

    boundary = "----ParfanBoundary2026"

    body = bytearray()

    for name, value in (
        ("chat_id", chat_id),
        ("caption", caption)
    ):
        body.extend(
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; "
            f"name=\"{name}\"\r\n\r\n"
            f"{value}\r\n".encode()
        )

    body.extend(
        f"--{boundary}\r\n"
        f"Content-Disposition: form-data; "
        f"name=\"photo\"; "
        f"filename=\"parfan_signal.png\"\r\n"
        f"Content-Type: image/png\r\n\r\n".encode()
    )

    body.extend(image_bytes)

    body.extend(
        f"\r\n--{boundary}--\r\n".encode()
    )

    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data=bytes(body),
        headers={
            "Content-Type":
            f"multipart/form-data; boundary={boundary}"
        }
    )

    with urllib.request.urlopen(req, timeout=40) as response:
        result = json.loads(
            response.read().decode()
        )

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram sendPhoto: {result}"
        )


def telegram_message(message):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()

    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": message
    }).encode()

    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=data
    )

    with urllib.request.urlopen(req, timeout=30) as response:
        result = json.loads(
            response.read().decode()
        )

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram sendMessage: {result}"
        )


def load_state():
    try:
        with open(
            STATE_FILE,
            "r",
            encoding="utf-8"
        ) as file:
            return json.load(file)

    except FileNotFoundError:
        return {}


def save_state(state):
    with open(
        STATE_FILE,
        "w",
        encoding="utf-8"
    ) as file:
        json.dump(state, file, indent=2)


def process_symbol(symbol, state):
    h1 = get_candles(symbol, "1h", 180)
    m5 = get_candles(symbol, "5m", 180)
    m1 = get_candles(symbol, "1m", 180)

    rsi1 = rsi_wilder(
        [c["close"] for c in h1],
        RSI_PERIOD
    )[-1]

    rsi5 = rsi_wilder(
        [c["close"] for c in m5],
        RSI_PERIOD
    )[-1]

    if rsi1 is None or rsi5 is None:
        return

    # PRIMER FILTRO: RSI 1H.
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

    # Aviso inicial de sobrecompra o sobreventa.
    if state.get(setup_key) != setup_id:
        label = (
            "SOBREVENTA"
            if side == "LONG"
            else "SOBRECOMPRA"
        )

        telegram_message(
            f"PARFAN | AVISO 1H\n"
            f"{symbol}\n"
            f"{label} RSI 14: {rsi1:.2f}\n"
            f"Precio: {h1[-1]['close']:.8g} USDT\n"
            "Esperando confirmación RSI 5M "
            "y cruce EMA 8/13 en 1M."
        )

        state[setup_key] = setup_id

    # SEGUNDO FILTRO: RSI 5M.
    if side == "LONG" and rsi5 > OVERSOLD:
        return

    if side == "SHORT" and rsi5 < OVERBOUGHT:
        return

    # TERCER FILTRO: CRUCE EMA 8/13 EN EXTREMO 1M.
    cross = detect_extreme_cross(m1)

    if not cross or cross["side"] != side:
        return

    cross_time = str(cross["time"])
    signal_key = f"{symbol}_{side}_entry"

    if state.get(signal_key) == cross_time:
        return

    # Entrada y ATR calculados hasta la vela del cruce.
    cross_candles = m1[:cross["index"] + 1]
    entry = cross["price"]

    current_atr = atr(
        cross_candles,
        ATR_PERIOD
    )

    if current_atr is None or current_atr <= 0:
        return

    # STOP LOSS Y TAKE PROFIT.
    risk = current_atr * ATR_STOP_MULTIPLIER

    if side == "LONG":
        sl = entry - risk
        tp1 = entry + risk * TP1_R
        tp2 = entry + risk * TP2_R
    else:
        sl = entry + risk
        tp1 = entry - risk * TP1_R
        tp2 = entry - risk * TP2_R

    chart = make_signal_chart(
        symbol,
        side,
        m1,
        entry,
        sl,
        tp1,
        tp2,
        rsi1,
        rsi5,
        cross
    )

    local_time = datetime.now(
        LOCAL_TZ
    ).strftime("%d/%m/%Y %H:%M ART")

    caption = (
        f"PARFAN | ENTRADA {side}\n"
        f"{symbol} PERPETUAL FUTURES\n"
        f"Entrada: {entry:.8g}\n"
        f"SL: {sl:.8g}\n"
        f"TP1: {tp1:.8g} | TP2: {tp2:.8g}\n"
        f"RSI 1H: {rsi1:.1f} | RSI 5M: {rsi5:.1f}\n"
        f"EMA 8/13 1M en extremo | {local_time}\n"
        "Solo señal informativa. No se ejecutan órdenes."
    )

    telegram_photo(caption, chart)

    state[signal_key] = cross_time

    print(
        f"SEÑAL {side} enviada: {symbol} @ {entry}"
    )


def main():
    for required in (
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID"
    ):
        if not os.getenv(required):
            raise RuntimeError(
                f"Falta el secreto {required}"
            )

    state = load_state()

    # PRUEBA DE TELEGRAM: SE ENVÍA UNA SOLA VEZ.
    if not state.get("telegram_test_sent"):
        telegram_message(
            "PARFAN TRADING ENGINE\n"
            "Conexion con Telegram funcionando correctamente."
        )

        state["telegram_test_sent"] = True
        save_state(state)

        print("Prueba de Telegram enviada correctamente.")

    errors = []

    for symbol in SYMBOLS:
        try:
            print(f"Analizando {symbol}...")
            process_symbol(symbol, state)

        except Exception as exc:
            errors.append(
                f"{symbol}: {exc}"
            )

            print(
                f"ERROR {symbol}: {exc}"
            )

    save_state(state)

    if errors:
        telegram_message(
            "PARFAN | ERRORES DE ANALISIS\n"
            + "\n".join(errors)
        )


if __name__ == "__main__":
    main()
        
