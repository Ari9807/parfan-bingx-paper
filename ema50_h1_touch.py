# -*- coding: utf-8 -*-
"""Alerta visual cuando la vela H1 toca la EMA 50 en BTC y ETH (BingX Perpetual)."""
import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from PIL import Image, ImageDraw, ImageFont

API = "https://open-api.bingx.com/openApi/swap/v3/quote/klines"
SYMBOLS = ("BTC-USDT", "ETH-USDT")
INTERVAL = "1h"
INTERVAL_MS = 3_600_000
EMA_PERIOD = 50
STATE_FILE = "ema50_h1_touch_state.json"
IMAGE_FILE = "ema50_touch_alert.png"
TZ = timezone(timedelta(hours=-3))

W, H = 900, 1200
BG = (5, 9, 16)
PANEL = (10, 18, 29)
WHITE = (242, 246, 252)
MUTED = (157, 174, 193)
GOLD = (255, 185, 45)
GREEN = (25, 220, 160)
RED = (255, 83, 91)
GRID = (25, 42, 59)


def request_json(url, attempts=4):
    last_error = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "EMA50-H1-Touch/1.0"})
            with urllib.request.urlopen(req, timeout=25) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if payload.get("code") != 0:
                raise RuntimeError("BingX API: " + str(payload))
            return payload
        except Exception as exc:
            last_error = exc
            if attempt + 1 < attempts:
                time.sleep(2 ** attempt)
    raise RuntimeError("No se pudo consultar BingX: " + repr(last_error))


def fetch_candles(symbol):
    query = urllib.parse.urlencode({"symbol": symbol, "interval": INTERVAL, "limit": 200})
    payload = request_json(API + "?" + query)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    candles = []

    for row in payload.get("data", []):
        if isinstance(row, dict):
            start = int(row.get("time", row.get("openTime", 0)))
            end = int(row.get("closeTime", start + INTERVAL_MS - 1))
            candle = {
                "time": start, "open": float(row["open"]), "high": float(row["high"]),
                "low": float(row["low"]), "close": float(row["close"]),
            }
        else:
            start = int(row[0])
            end = int(row[6]) if len(row) > 6 else start + INTERVAL_MS - 1
            candle = {
                "time": start, "open": float(row[1]), "high": float(row[2]),
                "low": float(row[3]), "close": float(row[4]),
            }
        candles.append((start, end, candle))

    candles.sort(key=lambda item: item[0])
    active = [item[2] for item in candles if item[1] >= now_ms]
    closed = [item[2] for item in candles if item[1] < now_ms]
    if not active:
        raise RuntimeError(symbol + ": BingX no devolvió la vela H1 en formación.")
    if len(closed) < EMA_PERIOD:
        raise RuntimeError(symbol + ": historial insuficiente para EMA 50.")
    return closed, active[-1]


def ema_series(closed, current):
    alpha = 2.0 / (EMA_PERIOD + 1.0)
    value = closed[0]["close"]
    result = []
    for candle in closed[1:]:
        value = alpha * candle["close"] + (1.0 - alpha) * value
        result.append(value)
    value = alpha * current["close"] + (1.0 - alpha) * value
    result.append(value)
    return result


def font(size, bold=False):
    path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


def fmt_price(value):
    if value >= 1000:
        return f"{value:,.2f}"
    if value >= 1:
        return f"{value:,.4f}"
    return f"{value:.6f}"


def create_image(symbol, candles, ema_values, ema, current):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)

    # Fondo técnico discreto.
    for x in range(0, W, 45):
        d.line((x, 0, x, H), fill=(8, 17, 28), width=1)
    for y in range(0, H, 45):
        d.line((0, y, W, y), fill=(8, 17, 28), width=1)

    d.rounded_rectangle((28, 25, W - 28, H - 25), radius=30, outline=GOLD, width=3)
    d.text((65, 55), symbol.replace("-", "/"), font=font(57, True), fill=WHITE)
    d.rounded_rectangle((690, 65, 825, 125), radius=18, fill=(7, 35, 54), outline=(0, 174, 255), width=2)
    d.text((724, 78), "H1", font=font(34, True), fill=WHITE)

    d.rounded_rectangle((60, 155, 840, 245), radius=20, fill=PANEL, outline=GOLD, width=2)
    d.text((95, 177), "TOQUE EMA 50", font=font(47, True), fill=GOLD)

    d.text((70, 280), "GRÁFICO DE PRECIO", font=font(22, True), fill=MUTED)
    d.text((70, 315), "Velas H1  ·  Única media móvil: EMA 50", font=font(20), fill=WHITE)

    # Gráfico de las últimas 65 velas con una sola EMA.
    visible = candles[-65:]
    ema_visible = ema_values[-len(visible):]
    x0, x1, y0, y1 = 75, 825, 390, 805
    d.rounded_rectangle((55, 365, 845, 835), radius=18, fill=(3, 8, 14), outline=GRID, width=2)

    raw_high = max(c["high"] for c in visible)
    raw_low = min(c["low"] for c in visible)
    pad = max((raw_high - raw_low) * 0.10, abs(raw_high) * 0.0005)
    top, bottom = raw_high + pad, raw_low - pad
    if top <= bottom:
        top, bottom = bottom + 1, bottom

    def py(price):
        return y1 - (price - bottom) / (top - bottom) * (y1 - y0)

    for i in range(5):
        gy = y0 + i * (y1 - y0) / 4
        d.line((x0, gy, x1, gy), fill=GRID, width=1)

    step = (x1 - x0) / len(visible)
    body_w = max(4, int(step * 0.55))
    ema_points = []
    for i, candle in enumerate(visible):
        cx = x0 + (i + 0.5) * step
        color = GREEN if candle["close"] >= candle["open"] else RED
        d.line((cx, py(candle["high"]), cx, py(candle["low"])), fill=color, width=2)
        ya, yb = py(candle["open"]), py(candle["close"])
        d.rectangle((cx - body_w / 2, min(ya, yb), cx + body_w / 2, max(ya, yb) if abs(ya-yb) > 2 else min(ya, yb)+2), fill=color)
        ema_points.append((cx, py(ema_visible[i])))

    if len(ema_points) > 1:
        d.line(ema_points, fill=GOLD, width=5, joint="curve")

    # Marca el contacto en la vela actual.
    last_x = x0 + (len(visible) - 0.5) * step
    touch_y = py(ema)
    d.ellipse((last_x - 15, touch_y - 15, last_x + 15, touch_y + 15), outline=WHITE, width=3)
    d.text((95, 780), "EMA 50", font=font(19, True), fill=GOLD)

    d.rounded_rectangle((60, 865, 840, 1000), radius=22, fill=PANEL, outline=GRID, width=2)
    d.text((95, 888), "PRECIO ACTUAL", font=font(21, True), fill=MUTED)
    d.text((95, 925), fmt_price(current["close"]), font=font(43, True), fill=WHITE)
    d.text((505, 888), "EMA 50", font=font(21, True), fill=MUTED)
    d.text((505, 925), fmt_price(ema), font=font(38, True), fill=GOLD)

    d.rounded_rectangle((60, 1030, 840, 1130), radius=20, fill=(24, 22, 13), outline=GOLD, width=2)
    d.text((92, 1050), "La vela de 1 hora está tocando la EMA 50.", font=font(23, True), fill=WHITE)
    d.text((92, 1090), "Aviso informativo; no es señal de compra ni venta.", font=font(17), fill=MUTED)

    im.save(IMAGE_FILE, "PNG", optimize=True)


def send_photo(symbol, candles, ema_values, ema, current):
    create_image(symbol, candles, ema_values, ema, current)
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("Faltan los secrets TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID.")

    boundary = "----EMA50TouchBoundary"
    body = bytearray()
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(f'Content-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n'.encode())
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(b'Content-Disposition: form-data; name="photo"; filename="ema50_touch_alert.png"\r\n')
    body.extend(b"Content-Type: image/png\r\n\r\n")
    with open(IMAGE_FILE, "rb") as image_file:
        body.extend(image_file.read())
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())

    req = urllib.request.Request(
        "https://api.telegram.org/bot" + token + "/sendPhoto",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=40) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError("Telegram rechazó la imagen: " + str(result))


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            state = json.load(file)
    except (OSError, ValueError):
        state = {}
    state.setdefault("armed", {"BTC-USDT": True, "ETH-USDT": True})
    return state


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)


def main():
    state = load_state()
    armed = state.setdefault("armed", {"BTC-USDT": True, "ETH-USDT": True})
    errors = []

    for index, symbol in enumerate(SYMBOLS):
        if index:
            time.sleep(2)
        try:
            closed, current = fetch_candles(symbol)
            candles = closed + [current]
            values = ema_series(closed, current)
            ema = values[-1]
            touched = current["low"] <= ema <= current["high"]
            distance_pct = abs(current["close"] - ema) / ema * 100.0
            is_armed = armed.get(symbol, True)

            # Rearma solo cuando el precio se aleja de la EMA al menos 0,20%.
            if not is_armed and not touched and distance_pct >= 0.20:
                armed[symbol] = True
                is_armed = True

            print(symbol, "EMA50", round(ema, 8), "price", current["close"],
                  "touched", touched, "armed", is_armed)

            if touched and is_armed:
                send_photo(symbol, candles, values, ema, current)
                armed[symbol] = False
                save_state(state)
                print("TELEGRAM IMAGE SENT:", symbol)
        except Exception as exc:
            error = symbol + ": " + repr(exc)
            errors.append(error)
            print("ERROR:", error)

    save_state(state)
    if errors:
        raise RuntimeError("Errores al revisar símbolos: " + " | ".join(errors))


if __name__ == "__main__":
    main()
