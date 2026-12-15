
import json
import os
import struct
import zlib
import urllib.parse
import urllib.request
from datetime import datetime, timezone

# PARFAN SIGNALS - RSI EXTREMES

SYMBOLS = ["BTC-USDT", "ETH-USDT", "XRP-USDT"]
INTERVAL = "1h"
STATE_FILE = "signals_state.json"

RSI_PERIOD = 14
OVERSOLD = 20
OVERBOUGHT = 80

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
        raise RuntimeError(f"Sin datos para {symbol}")

    rows.sort(key=lambda row: int(row[0]))

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    rows = [
        row for row in rows
        if int(row[6]) < now_ms
    ]

    closes = [float(row[4]) for row in rows]
    times = [int(row[6]) for row in rows]

    return closes, times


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


# --------------------------------------------------
# GENERADOR DE GRAFICO PNG SIN BIBLIOTECAS EXTERNAS
# --------------------------------------------------

def make_rsi_chart(values, symbol, current_rsi):
    width = 900
    height = 420
    pixels = bytearray([255, 255, 255] * width * height)

    def pixel(x, y, color):
        if 0 <= x < width and 0 <= y < height:
            pos = (y * width + x) * 3
            pixels[pos:pos + 3] = bytes(color)

    def line(x1, y1, x2, y2, color):
        dx = abs(x2 - x1)
        dy = abs(y2 - y1)
        steps = max(dx, dy, 1)

        for step in range(steps + 1):
            x = round(x1 + (x2 - x1) * step / steps)
            y = round(y1 + (y2 - y1) * step / steps)

            for ox in range(-1, 2):
                for oy in range(-1, 2):
                    pixel(x + ox, y + oy, color)

    left, right = 65, 860
    top, bottom = 35, 365

    def y_position(value):
        return round(bottom - value / 100 * (bottom - top))

    # Fondo y niveles RSI
    for level, color in [
        (20, (220, 60, 60)),
        (50, (150, 150, 150)),
        (80, (30, 160, 90))
    ]:
        y = y_position(level)
        line(left, y, right, y, color)

    # Límites del gráfico
    line(left, top, left, bottom, (80, 80, 80))
    line(left, bottom, right, bottom, (80, 80, 80))

    # Línea del RSI
    recent = values[-80:]
    points = []

    for index, value in enumerate(recent):
        if value is None:
            continue

        x = round(
            left + index * (right - left) /
            max(len(recent) - 1, 1)
        )

        y = y_position(value)
        points.append((x, y))

    for index in range(1, len(points)):
        line(
            points[index - 1][0],
            points[index - 1][1],
            points[index][0],
            points[index][1],
            (25, 160, 210)
        )

    # Indicador de valor actual
    if points:
        x, y = points[-1]

        for radius in range(7):
            for dx in range(-radius, radius + 1):
                for dy in range(-radius, radius + 1):
                    if dx * dx + dy * dy <= radius * radius:
                        pixel(x + dx, y + dy, (220, 50, 50))

    # Codificación PNG
    raw = b"".join(
        b"\x00" + bytes(pixels[y * width * 3:(y + 1) * width * 3])
        for y in range(height)
    )

    def png_chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
        )

    png = (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(
            b"IHDR",
            struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        )
        + png_chunk(b"IDAT", zlib.compress(raw))
        + png_chunk(b"IEND", b"")
    )

    return png


# --------------------------------------------------
# TELEGRAM - ENVIO DE IMAGEN
# --------------------------------------------------

def send_telegram_photo(message, photo):
    token = "".join(os.environ["TELEGRAM_BOT_TOKEN"].split())
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()

    if not token or not chat_id:
        raise RuntimeError("Credenciales de Telegram vacías")

    boundary = "----ParfanSignalsBoundary"

    fields = {
        "chat_id": chat_id,
        "caption": message
    }

    body = bytearray()

    for name, value in fields.items():
        body.extend(
            f"--{boundary}\r\n".encode()
        )
        body.extend(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
        )
        body.extend(value.encode())
        body.extend(b"\r\n")

    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        b'Content-Disposition: form-data; name="photo"; '
        b'filename="parfan_rsi.png"\r\n'
    )
    body.extend(b"Content-Type: image/png\r\n\r\n")
    body.extend(photo)
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())

    url = f"https://api.telegram.org/bot{token}/sendPhoto"

    request = urllib.request.Request(
        url,
        data=bytes(body),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}"
        }
    )

    with urllib.request.urlopen(request, timeout=40) as response:
        result = json.loads(response.read().decode())

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram rechazó la imagen: {result}"
        )


# --------------------------------------------------
# PROGRAMA PRINCIPAL
# --------------------------------------------------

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

        rsi = rsi_wilder(closes, RSI_PERIOD)

        i = len(rsi) - 1
        previous = i - 1

        current_rsi = rsi[i]
        previous_rsi = rsi[previous]

        if current_rsi is None or previous_rsi is None:
            print(f"{symbol}: RSI insuficiente")
            continue

        # Cruces de niveles extremos
        if previous_rsi > OVERSOLD and current_rsi <= OVERSOLD:
            alert_type = "SOBREVENTA"

        elif previous_rsi < OVERBOUGHT and current_rsi >= OVERBOUGHT:
            alert_type = "SOBRECOMPRA"

        else:
            print(
                f"{symbol}: sin alerta "
                f"(RSI: {current_rsi:.2f})"
            )
            continue

        key = f"{symbol}_{alert_type}"
        candle_id = str(times[-1])

        last_alert = state.get(key)

        if last_alert is not None:
            try:
                last_alert_ms = int(last_alert)
            except (TypeError, ValueError):
                last_alert_ms = 0

            if times[-1] - last_alert_ms < COOLDOWN_MS:
                print(f"{symbol}: cooldown activo")
                continue

        candle_date = datetime.fromtimestamp(
            times[-1] / 1000,
            tz=timezone.utc
        ).strftime("%Y-%m-%d %H:%M UTC")

        message = (
            f"PARFAN SIGNALS - {alert_type}\n"
            f"Par: {symbol}\n"
            f"Temporalidad: 1H\n"
            f"RSI 14: {current_rsi:.2f}\n"
            f"Nivel alcanzado: {OVERSOLD if alert_type == 'SOBREVENTA' else OVERBOUGHT}\n"
            f"Precio: {closes[-1]:.8g} USDT\n"
            f"Vela cerrada: {candle_date}\n"
            "Indicador técnico. No es una orden automática."
        )

        chart = make_rsi_chart(
            rsi,
            symbol,
            current_rsi
        )

        send_telegram_photo(message, chart)

        state[key] = candle_id

        with open(STATE_FILE, "w", encoding="utf-8") as file:
            json.dump(state, file, indent=2)

        print(
            f"Alerta enviada: {symbol} {alert_type} "
            f"RSI {current_rsi:.2f}"
        )


if __name__ == "__main__":
    main()
    
