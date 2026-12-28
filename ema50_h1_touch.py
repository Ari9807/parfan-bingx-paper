# -*- coding: utf-8 -*-
"""Alerta cuando la vela H1 toca la EMA 50 en BTC y ETH (BingX Perpetual)."""
import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

API = "https://open-api.bingx.com/openApi/swap/v3/quote/klines"
SYMBOLS = ("BTC-USDT", "ETH-USDT")
INTERVAL = "1h"
INTERVAL_MS = 3_600_000
EMA_PERIOD = 50
STATE_FILE = "ema50_h1_touch_state.json"
TZ = timezone(timedelta(hours=-3))


def request_json(url, attempts=4):
    last_error = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "EMA50-H1-Touch/1.0"}
            )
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
    query = urllib.parse.urlencode({
        "symbol": symbol,
        "interval": INTERVAL,
        "limit": 200,
    })
    payload = request_json(API + "?" + query)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    candles = []

    for row in payload.get("data", []):
        if isinstance(row, dict):
            start = int(row.get("time", row.get("openTime", 0)))
            end = int(row.get("closeTime", start + INTERVAL_MS - 1))
            candle = {
                "time": start,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
            }
        else:
            start = int(row[0])
            end = int(row[6]) if len(row) > 6 else start + INTERVAL_MS - 1
            candle = {
                "time": start,
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
            }
        candles.append((start, end, candle))

    candles.sort(key=lambda item: item[0])
    active = [item[2] for item in candles if item[1] >= now_ms]
    closed = [item[2] for item in candles if item[1] < now_ms]

    if not active:
        raise RuntimeError(
            symbol + ": BingX no devolvió la vela H1 en formación; no se genera alerta."
        )
    if len(closed) < EMA_PERIOD:
        raise RuntimeError(symbol + ": historial insuficiente para EMA 50.")

    return closed, active[-1]


def calculate_live_ema50(closed, current):
    # EMA de las velas cerradas y actualización con el cierre/precio actual de H1.
    alpha = 2.0 / (EMA_PERIOD + 1.0)
    value = closed[0]["close"]
    for candle in closed[1:]:
        value = alpha * candle["close"] + (1.0 - alpha) * value
    value = alpha * current["close"] + (1.0 - alpha) * value
    return value


def send_telegram(message):
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("Faltan los secrets TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID.")

    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": "true",
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://api.telegram.org/bot" + token + "/sendMessage",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError("Telegram rechazó el mensaje: " + str(result))


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            state = json.load(file)
    except (OSError, ValueError):
        state = {}

    # "armed" evita avisos repetidos hasta que el precio se aleje de la EMA.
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
            ema = calculate_live_ema50(closed, current)
            candle_time = str(current["time"])

            touched = current["low"] <= ema <= current["high"]
            distance_pct = abs(current["close"] - ema) / ema * 100.0
            is_armed = armed.get(symbol, True)

            # Rearmar solo después de una vela sin contacto cuyo cierre quede
            # al menos 0,20% alejado de la EMA. Así no alerta en cada vela
            # mientras el precio permanece pegado a la media.
            if not is_armed and not touched and distance_pct >= 0.20:
                armed[symbol] = True
                is_armed = True
                print("REARMED:", symbol, "distance_pct", round(distance_pct, 4))

            print(
                symbol,
                "H1", candle_time,
                "EMA50", round(ema, 8),
                "low", current["low"],
                "high", current["high"],
                "touched", touched,
                "distance_pct", round(distance_pct, 4),
                "armed", is_armed,
            )

            if touched and is_armed:
                local_time = datetime.fromtimestamp(
                    current["time"] / 1000, TZ
                ).strftime("%d/%m/%Y %H:%M")
                message = (
                    "TOQUE EMA 50 · " + symbol.replace("-", "/") + " · H1\n"
                    "La vela de 1 hora está tocando la EMA 50.\n"
                    "EMA 50: " + format(ema, ",.6f") + "\n"
                    "Máximo: " + format(current["high"], ",.6f") + "\n"
                    "Mínimo: " + format(current["low"], ",.6f") + "\n"
                    "Último precio: " + format(current["close"], ",.6f") + "\n"
                    "Apertura de la vela: " + local_time + " (UTC-3)\n"
                    "Aviso informativo; no es una señal de compra ni de venta."
                )
                send_telegram(message)
                armed[symbol] = False
                save_state(state)
                print("TELEGRAM SENT:", symbol, candle_time)
        except Exception as exc:
            error = symbol + ": " + repr(exc)
            errors.append(error)
            print("ERROR:", error)

    save_state(state)
    if errors:
        raise RuntimeError("Errores al revisar símbolos: " + " | ".join(errors))


if __name__ == "__main__":
    main()
