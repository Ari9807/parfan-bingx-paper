
import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone

PRODUCTS = ["XRP-USD", "BTC-USD", "ETH-USD"]
STATE_FILE = "signals_state.json"
API = "https://api.exchange.coinbase.com/products/{}/candles"

def get_candles(product):
    query = urllib.parse.urlencode({"granularity": 3600})
    req = urllib.request.Request(
        f"{API.format(product)}?{query}",
        headers={
            "User-Agent": "ParfanSignals/1.0",
            "Accept": "application/json"
        }
    )
    with urllib.request.urlopen(req, timeout=20) as response:
        rows = json.loads(response.read().decode())

    rows.sort(key=lambda row: row[0])

    now = int(datetime.now(timezone.utc).timestamp())
    rows = [r for r in rows if int(r[0]) + 3600 <= now]

    closes = [float(r[4]) for r in rows]
    times = [(int(r[0]) + 3600) * 1000 for r in rows]
    return closes, times

def ema(values, period):
    alpha = 2 / (period + 1)
    result = [values[0]]
    for value in values[1:]:
        result.append(alpha * value + (1-alpha) * result[-1])
    return result

def rsi_wilder(values, period=14):
    changes = [values[i] - values[i-1] for i in range(1, len(values))]
    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    result = [None] * period
    result.append(100 if avg_loss == 0 else
                  100 - 100/(1 + avg_gain/avg_loss))

    for i in range(period, len(gains)):
        avg_gain = (avg_gain*(period-1) + gains[i])/period
        avg_loss = (avg_loss*(period-1) + losses[i])/period
        result.append(100 if avg_loss == 0 else
                      100 - 100/(1 + avg_gain/avg_loss))
    return result

def send_telegram(message):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": message
    }).encode()

    req = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(req, timeout=20) as response:
        result = json.loads(response.read().decode())

    if not result.get("ok"):
        raise RuntimeError("Error enviando mensaje a Telegram")

def main():
    if not os.getenv("TELEGRAM_BOT_TOKEN") or not os.getenv("TELEGRAM_CHAT_ID"):
        raise RuntimeError("Faltan los secretos de Telegram")

    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {}

    for product in PRODUCTS:
        closes, times = get_candles(product)

        if len(closes) < 60:
            raise RuntimeError(f"Datos insuficientes: {product}")

        e8, e13, e20, e50 = [
            ema(closes, p) for p in (8, 13, 20, 50)
        ]
        rsi = rsi_wilder(closes)

        i = len(closes) - 1
        p = i - 1

        bullish = e8[i] > e13[i] > e20[i] and closes[i] > e50[i]
        bearish = e8[i] < e13[i] < e20[i] and closes[i] < e50[i]

        long_signal = bullish and rsi[p] is not None and rsi[i] is not None and rsi[p] <= 50 < rsi[i]
        short_signal = bearish and rsi[p] is not None and rsi[i] is not None and rsi[p] >= 50 > rsi[i]

        signal = "LONG" if long_signal else "SHORT" if short_signal else None

        if not signal:
            print(f"{product}: sin señal")
            continue

        key = f"{product}_{signal}"
        candle_id = str(times[i])

        if state.get(key) == candle_id:
            continue

        date = datetime.fromtimestamp(
            times[i]/1000, tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M UTC")

        message = (
            f"PARFAN SIGNALS - {signal}\n"
            f"Par: {product}\n"
            f"Temporalidad: 1H\n"
            f"Precio: {closes[i]:.8g} USD\n"
            f"RSI 14: {rsi[i]:.2f}\n"
            f"Vela cerrada: {date}\n"
            "Señal técnica; no garantiza resultados."
        )

        send_telegram(message)
        state[key] = candle_id
        print(f"Alerta enviada: {product} {signal}")

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)

if __name__ == "__main__":
    main()
        
