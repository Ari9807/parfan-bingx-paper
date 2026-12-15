
import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone

# PARFAN SIGNALS - BINGX SPOT

SYMBOLS = ["BTC-USDT", "ETH-USDT", "XRP-USDT"]
INTERVAL = "1h"
STATE_FILE = "signals_state.json"

# Perfil equilibrado
COOLDOWN_CANDLES = 3
COOLDOWN_MS = COOLDOWN_CANDLES * 60 * 60 * 1000

API_URL = "https://open-api.bingx.com/openApi/spot/v2/market/kline"


def get_candles(symbol):
    params = urllib.parse.urlencode({
        "symbol": symbol,
        "interval": INTERVAL,
        "limit": 250
    })

    url = f"{API_URL}?{params}"

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ParfanSignals/1.0"}
    )

    with urllib.request.urlopen(request, timeout=25) as response:
        result = json.loads(response.read().decode())

    if result.get("code") != 0:
        raise RuntimeError(
            f"BingX error para {symbol}: {result.get('msg')}"
        )

    rows = result.get("data", [])

    if not rows:
        raise RuntimeError(f"BingX no devolvió velas para {symbol}")

    rows.sort(key=lambda row: int(row[0]))

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    # Solo velas completamente cerradas
    rows = [
        row for row in rows
        if int(row[6]) < now_ms
    ]

    closes = [float(row[4]) for row in rows]
    close_times = [int(row[6]) for row in rows]

    return closes, close_times


def ema(values, period):
    alpha = 2 / (period + 1)
    result = [values[0]]

    for value in values[1:]:
        result.append(
            alpha * value + (1 - alpha) * result[-1]
        )

    return result


def rsi_wilder(values, period=14):
    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    gains = [max(change, 0) for change in changes]
    losses = [max(-change, 0) for change in changes]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    result = [None] * period

    result.append(
        100 if avg_loss == 0
        else 100 - 100 / (1 + avg_gain / avg_loss)
    )

    for i in range(period, len(gains)):
        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

        result.append(
            100 if avg_loss == 0
            else 100 - 100 / (1 + avg_gain / avg_loss)
        )

    return result


def send_telegram(message):
    token = "".join(os.environ["TELEGRAM_BOT_TOKEN"].split())
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()

    if not token or not chat_id:
        raise RuntimeError("Credenciales de Telegram vacías")

    url = f"https://api.telegram.org/bot{token}/sendMessage"

    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": message
    }).encode()

    request = urllib.request.Request(url, data=data)

    with urllib.request.urlopen(request, timeout=25) as response:
        result = json.loads(response.read().decode())

    if not result.get("ok"):
        raise RuntimeError("Telegram rechazó el mensaje")


def main():
    if not os.getenv("TELEGRAM_BOT_TOKEN"):
        raise RuntimeError("Falta TELEGRAM_BOT_TOKEN")

    if not os.getenv("TELEGRAM_CHAT_ID"):
        raise RuntimeError("Falta TELEGRAM_CHAT_ID")

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            state = json.load(file)
    except FileNotFoundError:
        state = {}

    for symbol in SYMBOLS:
        print(f"Analizando {symbol}...")

        closes, times = get_candles(symbol)

        if len(closes) < 60:
            raise RuntimeError(f"Datos insuficientes: {symbol}")

        ema8 = ema(closes, 8)
        ema13 = ema(closes, 13)
        ema20 = ema(closes, 20)
        ema50 = ema(closes, 50)

        rsi = rsi_wilder(closes, 14)

        i = len(closes) - 1
        previous = i - 1

        # Tendencia alcista
        bullish = (
            ema8[i] > ema13[i]
            and ema13[i] > ema20[i]
            and closes[i] > ema50[i]
        )

        # Tendencia bajista
        bearish = (
            ema8[i] < ema13[i]
            and ema13[i] < ema20[i]
            and closes[i] < ema50[i]
        )

        # Señal LONG equilibrada
        long_signal = (
            bullish
            and rsi[previous] is not None
            and rsi[i] is not None
            and 52 <= rsi[i] <= 68
            and rsi[i] > rsi[previous]
        )

        # Señal SHORT equilibrada
        short_signal = (
            bearish
            and rsi[previous] is not None
            and rsi[i] is not None
            and 32 <= rsi[i] <= 48
            and rsi[i] < rsi[previous]
        )

        signal = (
            "LONG" if long_signal
            else "SHORT" if short_signal
            else None
        )

        if signal is None:
            print(
                f"{symbol}: sin señal "
                f"(RSI: {rsi[i]:.2f})"
            )
            continue

        key = f"{symbol}_{signal}"
        candle_id = str(times[i])

        # Control de alertas repetidas
        last_alert = state.get(key)

        if last_alert is not None:
            try:
                last_alert_ms = int(last_alert)
            except (TypeError, ValueError):
                last_alert_ms = 0

            if int(times[i]) - last_alert_ms < COOLDOWN_MS:
                print(
                    f"{symbol}: período de espera activo "
                    f"para {signal}"
                )
                continue

        candle_date = datetime.fromtimestamp(
            times[i] / 1000,
            tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M UTC")

        message = (
            f"PARFAN SIGNALS - {signal}\n"
            f"Perfil: EQUILIBRADO\n"
            f"Par: {symbol}\n"
            f"Temporalidad: 1H\n"
            f"Precio: {closes[i]:.8g} USDT\n"
            f"RSI 14: {rsi[i]:.2f}\n"
            f"EMA 8: {ema8[i]:.8g}\n"
            f"EMA 13: {ema13[i]:.8g}\n"
            f"EMA 20: {ema20[i]:.8g}\n"
            f"EMA 50: {ema50[i]:.8g}\n"
            f"Vela cerrada: {candle_date}\n"
            "Señal técnica. No es una orden automática "
            "ni garantiza resultados."
        )

        send_telegram(message)

        state[key] = candle_id

        print(f"Alerta enviada: {symbol} {signal}")

    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, indent=2)


if __name__ == "__main__":
    main()
    
