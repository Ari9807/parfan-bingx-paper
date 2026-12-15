
import json
import os
import struct
import zlib
import urllib.parse
import urllib.request
from datetime import datetime, timezone

# ==================================================
# PARFAN SIGNALS
# RSI 5M + 1H | BTC, ETH, XRP
# Solo análisis y alertas. No ejecuta operaciones.
# ==================================================

SYMBOLS = ["BTC-USDT", "ETH-USDT", "XRP-USDT"]
TIMEFRAMES = {
    "5m": {"interval": "5m", "milliseconds": 5 * 60 * 1000},
    "1h": {"interval": "1h", "milliseconds": 60 * 60 * 1000},
}

STATE_FILE = "signals_state.json"

RSI_PERIOD = 14
OVERSOLD = 20
OVERBOUGHT = 80
COOLDOWN_CANDLES = 3

BINGX_API_URL = (
    "https://open-api.bingx.com/openApi/spot/v2/market/kline"
)

BLOCKMETRIC_URL = "https://api.blockmetric.io/v1/liqmap/BTC"


# ==================================================
# BINGX: VELAS CERRADAS
# ==================================================

def get_candles(symbol, interval):
    params = urllib.parse.urlencode({
        "symbol": symbol,
        "interval": interval,
        "limit": 250
    })

    url = f"{BINGX_API_URL}?{params}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ParfanSignals/1.0"}
    )

    with urllib.request.urlopen(request, timeout=25) as response:
        result = json.loads(response.read().decode())

    if result.get("code") != 0:
        raise RuntimeError(
            f"BingX error: {result.get('msg', 'Error desconocido')}"
        )

    rows = result.get("data", [])

    if not rows:
        raise RuntimeError("BingX no devolvió velas")

    rows.sort(key=lambda row: int(row[0]))

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    # Se descarta cualquier vela que todavía no haya cerrado.
    rows = [
        row for row in rows
        if int(row[6]) < now_ms
    ]

    closes = [float(row[4]) for row in rows]
    close_times = [int(row[6]) for row in rows]

    if len(closes) < RSI_PERIOD + 2:
        raise RuntimeError("No hay suficientes velas cerradas")

    return closes, close_times


# ==================================================
# RSI DE WILDER
# ==================================================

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

    def calculate_rsi(gain, loss):
        if loss == 0:
            return 100.0
        if gain == 0:
            return 0.0
        return 100 - 100 / (1 + gain / loss)

    result.append(calculate_rsi(avg_gain, avg_loss))

    for i in range(period, len(gains)):
        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

        result.append(calculate_rsi(avg_gain, avg_loss))

    return result


# ==================================================
# GENERADOR DE GRAFICO RSI PNG
# ==================================================

def make_rsi_chart(values):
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

    # Niveles 20, 50 y 80.
    for level, color in [
        (20, (220, 60, 60)),
        (50, (150, 150, 150)),
        (80, (30, 160, 90))
    ]:
        y = y_position(level)
        line(left, y, right, y, color)

    line(left, top, left, bottom, (80, 80, 80))
    line(left, bottom, right, bottom, (80, 80, 80))

    recent = values[-80:]
    points = []

    for index, value in enumerate(recent):
        if value is None:
            continue

        x = round(
            left + index * (right - left) /
            max(len(recent) - 1, 1)
        )

        points.append((x, y_position(value)))

    for index in range(1, len(points)):
        line(
            points[index - 1][0],
            points[index - 1][1],
            points[index][0],
            points[index][1],
            (25, 160, 210)
        )

    if points:
        x, y = points[-1]

        for radius in range(7):
            for dx in range(-radius, radius + 1):
                for dy in range(-radius, radius + 1):
                    if dx * dx + dy * dy <= radius * radius:
                        pixel(x + dx, y + dy, (220, 50, 50))

    raw = b"".join(
        b"\x00" + bytes(
            pixels[y * width * 3:(y + 1) * width * 3]
        )
        for y in range(height)
    )

    def png_chunk(kind, data):
        return (
            struct.pack(">I", len(data))
            + kind + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(
            b"IHDR",
            struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        )
        + png_chunk(b"IDAT", zlib.compress(raw))
        + png_chunk(b"IEND", b"")
    )


# ==================================================
# TELEGRAM: ENVIO DE MENSAJES
# ==================================================

def send_telegram_message(message):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()

    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": message
    }).encode()

    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=data
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode())

    if not result.get("ok"):
        raise RuntimeError("Telegram no pudo enviar el mensaje")


# ==================================================
# TELEGRAM: ENVIO DE GRAFICOS
# ==================================================

def send_telegram_photo(message, photo):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()

    boundary = "----ParfanSignalsBoundary"

    body = bytearray()

    for name, value in {
        "chat_id": chat_id,
        "caption": message
    }.items():
        body.extend(f"--{boundary}\r\n".encode())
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

    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        data=bytes(body),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}"
        }
    )

    with urllib.request.urlopen(request, timeout=40) as response:
        result = json.loads(response.read().decode())

    if not result.get("ok"):
        raise RuntimeError("Telegram no pudo enviar el gráfico")


# ==================================================
# BLOCKMETRIC: MAPA DE LIQUIDACIONES BTC
# ==================================================

def get_btc_liquidation_zones():
    api_key = os.getenv("BLOCKMETRIC_API_KEY", "").strip()

    if not api_key:
        raise RuntimeError("Falta BLOCKMETRIC_API_KEY")

    request = urllib.request.Request(
        BLOCKMETRIC_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "ParfanSignals/1.0"
        }
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode())

    data = result.get("data", {})
    buckets = data.get("buckets", [])
    mark = data.get("mark")

    if not buckets or mark is None:
        raise RuntimeError("Blockmetric devolvió datos incompletos")

    mark = float(mark)

    # Zonas estimadas por debajo y por encima del precio de referencia.
    long_zones = []
    short_zones = []

    for bucket in buckets:
        price = float(bucket.get("px", 0))
        long_usd = float(bucket.get("longUsd", 0))
        short_usd = float(bucket.get("shortUsd", 0))

        if price <= 0:
            continue

        if price < mark and long_usd > 0:
            long_zones.append((price, long_usd))

        if price > mark and short_usd > 0:
            short_zones.append((price, short_usd))

    long_zones.sort(key=lambda item: item[1], reverse=True)
    short_zones.sort(key=lambda item: item[1], reverse=True)

    def format_zones(zones):
        if not zones:
            return "Sin zonas disponibles"

        return "\n".join(
            f"• ${price:,.2f} | ${amount:,.0f}"
            for price, amount in zones[:3]
        )

    attribution = result.get("meta", {}).get("attribution", {})
    attribution_text = ""

    if isinstance(attribution, dict):
        attribution_text = attribution.get("text", "")

    message = (
        "MAPA DE LIQUIDACIONES BTC\n"
        f"Precio de referencia: ${mark:,.2f}\n\n"
        "POSIBLES LIQUIDACIONES LONG (debajo):\n"
        f"{format_zones(long_zones)}\n\n"
        "POSIBLES LIQUIDACIONES SHORT (encima):\n"
        f"{format_zones(short_zones)}\n\n"
        "Fuente: Blockmetric. Cobertura limitada a las posiciones "
        "rastreadas por su fuente; no representa todo el mercado."
    )

    if attribution_text:
        message += f"\n{attribution_text}"

    return message


# ==================================================
# PROGRAMA PRINCIPAL
# ==================================================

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

    rsi_report = []
    errors = []

    # Analiza los tres pares en ambas temporalidades.
    for symbol in SYMBOLS:
        for timeframe, config in TIMEFRAMES.items():
            print(f"Analizando {symbol} en {timeframe}...")

            try:
                closes, times = get_candles(
                    symbol,
                    config["interval"]
                )

                rsi = rsi_wilder(closes, RSI_PERIOD)

                current_rsi = rsi[-1]
                previous_rsi = rsi[-2]

                if current_rsi is None or previous_rsi is None:
                    raise RuntimeError("RSI insuficiente")

                rsi_report.append(
                    f"{symbol} {timeframe}: {current_rsi:.2f}"
                )

                print(
                    f"{symbol} {timeframe}: RSI {current_rsi:.2f}"
                )

                # Detecta cruces en vela cerrada.
                alert_type = None

                if previous_rsi > OVERSOLD and current_rsi <= OVERSOLD:
                    alert_type = "SOBREVENTA"

                elif previous_rsi < OVERBOUGHT and current_rsi >= OVERBOUGHT:
                    alert_type = "SOBRECOMPRA"

                if alert_type is None:
                    continue

                # Cada par, temporalidad y tipo tiene su propio cooldown.
                key = f"{symbol}_{timeframe}_{alert_type}"
                candle_id = str(times[-1])

                last_alert = state.get(key)

                if last_alert is not None:
                    try:
                        last_alert_ms = int(last_alert)
                    except (TypeError, ValueError):
                        last_alert_ms = 0

                    cooldown_ms = (
                        COOLDOWN_CANDLES * config["milliseconds"]
                    )

                    if times[-1] - last_alert_ms < cooldown_ms:
                        print(f"{key}: cooldown activo")
                        continue

                candle_date = datetime.fromtimestamp(
                    times[-1] / 1000,
                    tz=timezone.utc
                ).strftime("%Y-%m-%d %H:%M UTC")

                level = (
                    OVERSOLD
                    if alert_type == "SOBREVENTA"
                    else OVERBOUGHT
                )

                message = (
                    f"PARFAN SIGNALS - {alert_type}\n"
                    f"Par: {symbol}\n"
                    f"Temporalidad: {timeframe}\n"
                    f"RSI 14: {current_rsi:.2f}\n"
                    f"Nivel alcanzado: {level}\n"
                    f"Precio: {closes[-1]:.8g} USDT\n"
                    f"Vela cerrada: {candle_date}\n"
                    "Indicador técnico. No es una orden automática."
                )

                chart = make_rsi_chart(rsi)
                send_telegram_photo(message, chart)

                state[key] = candle_id

                print(
                    f"Alerta enviada: {key} "
                    f"RSI {current_rsi:.2f}"
                )

            except Exception as error:
                error_message = f"{symbol} {timeframe}: {error}"
                errors.append(error_message)
                print(f"ERROR: {error_message}")

    # Guarda el estado de alertas.
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, indent=2)

    # Informe horario: se envía una sola vez por hora.
    now = datetime.now(timezone.utc)
    current_hour = now.strftime("%Y-%m-%d-%H")

    if state.get("last_hourly_report") != current_hour:
        report = (
            "PARFAN SIGNALS - INFORME RSI\n\n"
            + "\n".join(rsi_report)
        )

        if errors:
            report += "\n\nERRORES:\n" + "\n".join(errors)

        try:
            send_telegram_message(report)
            state["last_hourly_report"] = current_hour
        except Exception as error:
            print(f"Error enviando informe RSI: {error}")

        # El mapa se consulta una vez por informe horario.
        try:
            liquidation_message = get_btc_liquidation_zones()
            send_telegram_message(liquidation_message)
        except Exception as error:
            print(f"Error Blockmetric: {error}")
            try:
                send_telegram_message(
                    "MAPA BTC: no se pudo consultar Blockmetric.\n"
                    f"Detalle: {error}"
                )
            except Exception:
                pass

        with open(STATE_FILE, "w", encoding="utf-8") as file:
            json.dump(state, file, indent=2)

    print("Análisis finalizado.")


if __name__ == "__main__":
    main()
    
