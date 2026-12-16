import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

# PARFAN TRADING ENGINE
# Alertas secuenciales por Telegram. No ejecuta operaciones.

SYMBOLS = [
    "BTC-USDT",
    "ETH-USDT",
    "XRP-USDT",
    "SOL-USDT",
    "LINK-USDT",
    "ADA-USDT",
    "AVAX-USDT",
]

BASE_URL = "https://open-api.bingx.com"
KLINES_PATH = "/openApi/swap/v3/quote/klines"
STATE_FILE = "signals_state.json"

RSI_PERIOD = 14

# Umbrales de la secuencia SHORT
SHORT_RSI_1H = 75.0
SHORT_RSI_5M = 75.0
SHORT_RSI_1M = 70.0

# Umbrales de la secuencia LONG
LONG_RSI_1H = 25.0
LONG_RSI_5M = 25.0
LONG_RSI_1M = 30.0

LOCAL_TZ = timezone(timedelta(hours=-3))

INTERVAL_MS = {
    "1m": 60_000,
    "5m": 300_000,
    "1h": 3_600_000,
}


def http_json(url):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ParfanTradingEngine/1.0"},
    )

    with urllib.request.urlopen(request, timeout=25) as response:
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
        "limit": limit,
    })

    rows = http_json(f"{BASE_URL}{KLINES_PATH}?{query}")

    if not rows:
        raise RuntimeError(f"Sin velas para {symbol} {interval}")

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    candles_by_time = {}

    for row in rows:
        if isinstance(row, dict):
            timestamp = int(row.get("time", row.get("openTime", 0)))
            candle = {
                "time": timestamp,
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume", 0)),
            }
            close_time = timestamp + INTERVAL_MS[interval]
        else:
            timestamp = int(row[0])
            candle = {
                "time": timestamp,
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5]),
            }
            close_time = (
                int(row[6]) + 1
                if len(row) > 6
                else timestamp + INTERVAL_MS[interval]
            )

        # Solo trabajar con velas cerradas.
        if close_time <= now_ms:
            candles_by_time[timestamp] = candle

    candles = [
        candles_by_time[timestamp]
        for timestamp in sorted(candles_by_time)
    ]

    if len(candles) < RSI_PERIOD + 2:
        raise RuntimeError(
            f"Velas cerradas insuficientes para RSI: {symbol} {interval}"
        )

    return candles


def rsi_wilder_series(closes, period=RSI_PERIOD):
    """Devuelve un RSI por cierre; los primeros valores no disponibles son None."""
    if len(closes) < period + 1:
        return [None] * len(closes)

    changes = [
        closes[index] - closes[index - 1]
        for index in range(1, len(closes))
    ]
    gains = [max(change, 0.0) for change in changes]
    losses = [max(-change, 0.0) for change in changes]

    average_gain = sum(gains[:period]) / period
    average_loss = sum(losses[:period]) / period

    def calculate_rsi(gain, loss):
        if loss == 0:
            return 100.0 if gain > 0 else 50.0
        if gain == 0:
            return 0.0
        relative_strength = gain / loss
        return 100.0 - (100.0 / (1.0 + relative_strength))

    values = [None] * period
    values.append(calculate_rsi(average_gain, average_loss))

    for index in range(period, len(gains)):
        average_gain = (
            average_gain * (period - 1) + gains[index]
        ) / period
        average_loss = (
            average_loss * (period - 1) + losses[index]
        ) / period
        values.append(calculate_rsi(average_gain, average_loss))

    return values


def rsi_values(candles):
    closes = [candle["close"] for candle in candles]
    return rsi_wilder_series(closes)


def telegram_message(message):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()

    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": message,
    }).encode()

    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=data,
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))

    if not result.get("ok"):
        raise RuntimeError(f"Telegram sendMessage: {result}")


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            state = json.load(file)
            return state if isinstance(state, dict) else {}
    except FileNotFoundError:
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, indent=2)


def candle_close_time(candle, interval):
    return candle["time"] + INTERVAL_MS[interval]


def find_threshold_candle(
    candles,
    rsi_series,
    interval,
    after_close_ms,
    last_checked_close_ms,
    threshold,
    direction,
):
    """
    Busca una vela cerrada posterior al paso anterior.
    direction='above': RSI >= threshold.
    direction='below': RSI <= threshold.
    """
    for candle, rsi_value in zip(candles, rsi_series):
        close_ms = candle_close_time(candle, interval)

        if close_ms <= after_close_ms:
            continue
        if close_ms <= last_checked_close_ms:
            continue
        if rsi_value is None:
            continue

        reached = (
            rsi_value >= threshold
            if direction == "above"
            else rsi_value <= threshold
        )

        if reached:
            return candle, rsi_value

    return None, None


def process_symbol(symbol, state):
    h1 = get_candles(symbol, "1h", 180)
    m5 = get_candles(symbol, "5m", 250)
    m1 = get_candles(symbol, "1m", 250)

    rsi1h_series = rsi_values(h1)
    rsi5m_series = rsi_values(m5)
    rsi1m_series = rsi_values(m1)

    rsi1h = rsi1h_series[-1]
    rsi5m = rsi5m_series[-1]
    rsi1m = rsi1m_series[-1]

    if rsi1h is None or rsi5m is None or rsi1m is None:
        return

    sequence_key = f"{symbol}_sequence"
    sequence = state.get(sequence_key, {"stage": 0})

    # Secuencia terminada: se rearma al volver el RSI 1H a zona neutral.
    if sequence.get("stage") == 3:
        if LONG_RSI_1H < rsi1h < SHORT_RSI_1H:
            state[sequence_key] = {"stage": 0}
            print(f"{symbol}: secuencia rearmada; RSI 1H volvió a zona neutral.")
        return

    stage = int(sequence.get("stage", 0))

    # ETAPA 1: RSI 1H. La secuencia queda activa aunque luego salga del umbral.
    if stage == 0:
        if rsi1h >= SHORT_RSI_1H:
            side = "SHORT"
            direction = "above"
            threshold_1h = SHORT_RSI_1H
            threshold_5m = SHORT_RSI_5M
            threshold_1m = SHORT_RSI_1M
        elif rsi1h <= LONG_RSI_1H:
            side = "LONG"
            direction = "below"
            threshold_1h = LONG_RSI_1H
            threshold_5m = LONG_RSI_5M
            threshold_1m = LONG_RSI_1M
        else:
            return

        h1_candle = h1[-1]
        h1_close_ms = candle_close_time(h1_candle, "1h")

        telegram_message(
            f"PARFAN | AVISO 1/3 - {side}\n"
            f"{symbol}\n"
            f"RSI 1H: {rsi1h:.2f}\n"
            f"Umbral: {'75 o más' if side == 'SHORT' else '25 o menos'}\n"
            f"Precio: {h1_candle['close']:.8g} USDT\n"
            "Primer filtro activado. Esperando RSI 5M."
        )

        sequence = {
            "stage": 1,
            "side": side,
            "h1_close_ms": h1_close_ms,
            "last_m5_checked_ms": h1_close_ms,
            "threshold_5m": threshold_5m,
            "threshold_1m": threshold_1m,
            "direction": direction,
        }
        state[sequence_key] = sequence
        stage = 1
        print(f"{symbol} {side}: aviso 1H enviado.")

    side = sequence["side"]
    direction = sequence["direction"]

    # ETAPA 2: buscar si alguna vela 5M posterior al aviso 1H alcanzó el umbral.
    if stage == 1:
        m5_candle, m5_rsi_at_hit = find_threshold_candle(
            candles=m5,
            rsi_series=rsi5m_series,
            interval="5m",
            after_close_ms=sequence["h1_close_ms"],
            last_checked_close_ms=sequence.get("last_m5_checked_ms", 0),
            threshold=sequence["threshold_5m"],
            direction=direction,
        )

        latest_m5_close_ms = candle_close_time(m5[-1], "5m")
        sequence["last_m5_checked_ms"] = max(
            sequence.get("last_m5_checked_ms", 0),
            latest_m5_close_ms,
        )

        if m5_candle is not None:
            m5_close_ms = candle_close_time(m5_candle, "5m")

            telegram_message(
                f"PARFAN | AVISO 2/3 - {side}\n"
                f"{symbol}\n"
                f"RSI 1H actual: {rsi1h:.2f}\n"
                f"RSI 5M al alcanzar el umbral: {m5_rsi_at_hit:.2f}\n"
                f"Umbral RSI 5M: {'75 o más' if side == 'SHORT' else '25 o menos'}\n"
                "Segundo filtro activado. Esperando RSI 1M."
            )

            sequence.update({
                "stage": 2,
                "m5_close_ms": m5_close_ms,
                "last_m1_checked_ms": m5_close_ms,
            })
            state[sequence_key] = sequence
            stage = 2
            print(f"{symbol} {side}: aviso 5M enviado.")

    # ETAPA 3: buscar cualquier vela 1M posterior al aviso 5M que toque el umbral.
    if stage == 2:
        m1_candle, m1_rsi_at_hit = find_threshold_candle(
            candles=m1,
            rsi_series=rsi1m_series,
            interval="1m",
            after_close_ms=sequence["m5_close_ms"],
            last_checked_close_ms=sequence.get("last_m1_checked_ms", 0),
            threshold=sequence["threshold_1m"],
            direction=direction,
        )

        latest_m1_close_ms = candle_close_time(m1[-1], "1m")
        sequence["last_m1_checked_ms"] = max(
            sequence.get("last_m1_checked_ms", 0),
            latest_m1_close_ms,
        )

        if m1_candle is not None:
            local_time = datetime.fromtimestamp(
                candle_close_time(m1_candle, "1m") / 1000,
                LOCAL_TZ,
            ).strftime("%d/%m/%Y %H:%M ART")

            telegram_message(
                f"PARFAN | AVISO 3/3 - {side}\n"
                f"{symbol}\n"
                f"RSI 1H actual: {rsi1h:.2f}\n"
                f"RSI 5M actual: {rsi5m:.2f}\n"
                f"RSI 1M al alcanzar el umbral: {m1_rsi_at_hit:.2f}\n"
                f"Umbral RSI 1M: {'70 o más' if side == 'SHORT' else '30 o menos'}\n"
                f"Precio de cierre: {m1_candle['close']:.8g} USDT\n"
                f"Hora: {local_time}\n"
                "Secuencia completa. Aviso informativo: no se ejecutan órdenes."
            )

            sequence["stage"] = 3
            sequence["m1_close_ms"] = candle_close_time(m1_candle, "1m")
            state[sequence_key] = sequence
            print(f"{symbol} {side}: secuencia completa; aviso 1M enviado.")

    state[sequence_key] = sequence


def main():
    for required in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        if not os.getenv(required):
            raise RuntimeError(f"Falta el secreto {required}")

    state = load_state()

    # Prueba de Telegram: se envía una sola vez.
    if not state.get("telegram_test_sent"):
        telegram_message(
            "PARFAN TRADING ENGINE\n"
            "Conexión con Telegram funcionando correctamente."
        )
        state["telegram_test_sent"] = True
        save_state(state)
        print("Prueba de Telegram enviada correctamente.")

    errors = []

    for symbol in SYMBOLS:
        try:
            print(f"Analizando {symbol}...")
            process_symbol(symbol, state)
        except Exception as error:
            errors.append(f"{symbol}: {error}")
            print(f"ERROR {symbol}: {error}")

    save_state(state)

    if errors:
        telegram_message(
            "PARFAN | ERRORES DE ANALISIS\n" + "\n".join(errors)
        )


if __name__ == "__main__":
    main()
            
