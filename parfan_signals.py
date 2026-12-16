
import json
import os
import time
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

# ============================================================
# PARFAN TRADING ENGINE
# Alertas por Telegram. NO ejecuta operaciones.
#
# Secuencia:
# 1) RSI 1H >= 75 (SHORT) o <= 25 (LONG)
# 2) RSI 5M confirma el mismo extremo
# 3) Se calcula entrada/SL/TP y se envía gráfico a Telegram.
# 4) El usuario revisa RSI 1M y decide manualmente.
#
# R:R fijo 1:4. EMA 8/13 para entrada sugerida.
# Presión compradora/vendedora: ESTIMACIÓN por volumen de velas
# alcistas/bajistas; no equivale al volumen agresor real.
# ============================================================

SYMBOLS = [
    "BTC-USDT", "ETH-USDT", "XRP-USDT", "SOL-USDT",
    "LINK-USDT", "ADA-USDT", "AVAX-USDT",
]

BASE_URL = "https://open-api.bingx.com"
KLINES_PATH = "/openApi/swap/v3/quote/klines"
STATE_FILE = "signals_state.json"
CHART_FILE = "parfan_signal.png"

RSI_PERIOD = 14
SHORT_RSI_1H = 75.0
SHORT_RSI_5M = 75.0
LONG_RSI_1H = 25.0
LONG_RSI_5M = 25.0

EMA_FAST = 8
EMA_SLOW = 13
ATR_PERIOD = 14
SWING_LOOKBACK = 10
RR_RATIO = 4.0
VOLUME_LOOKBACK = 20

LOCAL_TZ = timezone(timedelta(hours=-3))
INTERVAL_MS = {"1m": 60_000, "5m": 300_000, "1h": 3_600_000}
LAST_REQUEST_TIME = 0.0
REQUEST_INTERVAL_SECONDS = 8.0
MAX_REQUEST_ATTEMPTS = 4


def http_json(url):
    global LAST_REQUEST_TIME

    for attempt in range(MAX_REQUEST_ATTEMPTS):
        wait = REQUEST_INTERVAL_SECONDS - (
            time.monotonic() - LAST_REQUEST_TIME
        )

        if wait > 0:
            time.sleep(wait)

        request = urllib.request.Request(
            url,
            headers={"User-Agent": "ParfanTradingEngine/2.0"}
        )

        retry_after = None

        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                raw = response.read().decode("utf-8")

            LAST_REQUEST_TIME = time.monotonic()
            result = json.loads(raw)

            if result.get("code") == 0:
                return result.get("data", [])

            error_text = (
                f"BingX {result.get('code')}: "
                f"{result.get('msg', 'Error desconocido')}"
            )

            if str(result.get("code")) != "100410":
                raise RuntimeError(error_text)

        except urllib.error.HTTPError as error:
            LAST_REQUEST_TIME = time.monotonic()
            retry_after = error.headers.get("Retry-After")

            if error.code not in (418, 429):
                raise

            error_text = (
                f"HTTP {error.code}: límite de solicitudes BingX"
            )

        except (urllib.error.URLError, TimeoutError) as error:
            LAST_REQUEST_TIME = time.monotonic()
            error_text = f"Error de conexión con BingX: {error}"

        if attempt == MAX_REQUEST_ATTEMPTS - 1:
            raise RuntimeError(
                f"{error_text}. Se agotaron los reintentos."
            )

        delay = 30 * (2 ** attempt)

        if retry_after:
            try:
                delay = max(delay, int(retry_after))
            except (ValueError, TypeError):
                pass

        print(
            f"{error_text}. Reintento "
            f"{attempt + 1}/{MAX_REQUEST_ATTEMPTS - 1} "
            f"en {delay}s."
        )

        time.sleep(delay)

    raise RuntimeError("BingX: se agotaron los reintentos")


def get_candles(symbol, interval, limit=250):
    query = urllib.parse.urlencode({
        "symbol": symbol, "interval": interval, "limit": limit
    })
    rows = http_json(f"{BASE_URL}{KLINES_PATH}?{query}")
    if not rows:
        raise RuntimeError(f"Sin velas para {symbol} {interval}")

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    by_time = {}
    for row in rows:
        if isinstance(row, dict):
            ts = int(row.get("time", row.get("openTime", 0)))
            candle = {
                "time": ts, "open": float(row["open"]),
                "high": float(row["high"]), "low": float(row["low"]),
                "close": float(row["close"]), "volume": float(row.get("volume", 0)),
            }
            close_time = ts + INTERVAL_MS[interval]
        else:
            ts = int(row[0])
            candle = {
                "time": ts, "open": float(row[1]), "high": float(row[2]),
                "low": float(row[3]), "close": float(row[4]),
                "volume": float(row[5]),
            }
            close_time = int(row[6]) + 1 if len(row) > 6 else ts + INTERVAL_MS[interval]
        if close_time <= now_ms:
            by_time[ts] = candle

    candles = [by_time[t] for t in sorted(by_time)]
    if len(candles) < RSI_PERIOD + 2:
        raise RuntimeError(f"Velas cerradas insuficientes: {symbol} {interval}")
    return candles


def rsi_series(closes, period=RSI_PERIOD):
    if len(closes) < period + 1:
        return [None] * len(closes)
    changes = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    def value(gain, loss):
        if loss == 0:
            return 100.0 if gain > 0 else 50.0
        if gain == 0:
            return 0.0
        rs = gain / loss
        return 100.0 - 100.0 / (1.0 + rs)

    values = [None] * period + [value(avg_gain, avg_loss)]
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        values.append(value(avg_gain, avg_loss))
    return values


def ema_series(values, period):
    if len(values) < period:
        return [None] * len(values)
    alpha = 2.0 / (period + 1.0)
    result = [None] * (period - 1)
    current = sum(values[:period]) / period
    result.append(current)
    for value in values[period:]:
        current = alpha * value + (1 - alpha) * current
        result.append(current)
    return result


def atr_series(candles, period=ATR_PERIOD):
    trs = []
    for i, c in enumerate(candles):
        if i == 0:
            tr = c["high"] - c["low"]
        else:
            prev = candles[i - 1]["close"]
            tr = max(c["high"] - c["low"], abs(c["high"] - prev), abs(c["low"] - prev))
        trs.append(tr)
    return ema_series(trs, period)


def dmi_adx(candles, period=14):
    """Calcula +DI, -DI y ADX con suavizado de Wilder."""
    if len(candles) < period * 2 + 2:
        raise RuntimeError("Velas insuficientes para ADX/DMI")
    tr_values, plus_values, minus_values = [], [], []
    for i in range(1, len(candles)):
        cur, prev = candles[i], candles[i - 1]
        up = cur["high"] - prev["high"]
        down = prev["low"] - cur["low"]
        plus_values.append(up if up > down and up > 0 else 0.0)
        minus_values.append(down if down > up and down > 0 else 0.0)
        tr_values.append(max(cur["high"] - cur["low"],
                             abs(cur["high"] - prev["close"]),
                             abs(cur["low"] - prev["close"])))
    tr_s = sum(tr_values[:period])
    plus_s = sum(plus_values[:period])
    minus_s = sum(minus_values[:period])
    dx_rows = []
    for i in range(period, len(tr_values)):
        if i > period:
            tr_s += tr_values[i] - tr_s / period
            plus_s += plus_values[i] - plus_s / period
            minus_s += minus_values[i] - minus_s / period
        plus_di = 100 * plus_s / tr_s if tr_s else 0.0
        minus_di = 100 * minus_s / tr_s if tr_s else 0.0
        denom = plus_di + minus_di
        dx = 100 * abs(plus_di - minus_di) / denom if denom else 0.0
        dx_rows.append((plus_di, minus_di, dx))
    if len(dx_rows) < period:
        raise RuntimeError("Datos insuficientes para ADX")
    adx = sum(row[2] for row in dx_rows[:period]) / period
    for _, _, dx in dx_rows[period:]:
        adx = (adx * (period - 1) + dx) / period
    return dx_rows[-1][0], dx_rows[-1][1], adx


def adx_interpretation(plus_di, minus_di, adx, side):
    strength = "DÉBIL" if adx < 20 else ("EN DESARROLLO" if adx < 25 else "FUERTE")
    dominant = "+DI compradores" if plus_di > minus_di else "-DI vendedores"
    aligned = minus_di > plus_di if side == "SHORT" else plus_di > minus_di
    return strength, dominant, ("ACOMPAÑA" if aligned else "NO ACOMPAÑA")


def candle_close_ms(candle, interval):
    return candle["time"] + INTERVAL_MS[interval]


def find_new_threshold(candles, values, interval, after_ms, last_checked_ms, threshold, side):
    for candle, rsi in zip(candles, values):
        close_ms = candle_close_ms(candle, interval)
        if close_ms <= max(after_ms, last_checked_ms) or rsi is None:
            continue
        if (side == "SHORT" and rsi >= threshold) or (side == "LONG" and rsi <= threshold):
            return candle, rsi
    return None, None


def telegram_request(method, fields=None, photo_path=None):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()
    url = f"https://api.telegram.org/bot{token}/{method}"

    if photo_path:
        boundary = "----ParfanBoundary7MA4YWxkTrZu0gW"
        chunks = []

        def add_field(name, value):
            chunks.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode()
            )

        add_field("chat_id", chat_id)
        for name, value in (fields or {}).items():
            add_field(name, value)
        filename = os.path.basename(photo_path)
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{filename}\"\r\nContent-Type: image/png\r\n\r\n".encode()
        )
        with open(photo_path, "rb") as f:
            chunks.append(f.read())
        chunks.append(f"\r\n--{boundary}--\r\n".encode())
        body = b"".join(chunks)
        request = urllib.request.Request(
            url, data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
        )
    else:
        data = {"chat_id": chat_id}
        data.update(fields or {})
        request = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode())

    with urllib.request.urlopen(request, timeout=35) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(f"Telegram {method}: {result}")
    return result


def telegram_message(message):
    telegram_request("sendMessage", {"text": message})


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def volume_pressure(candles):
    sample = candles[-VOLUME_LOOKBACK:]
    buy_est = sum(c["volume"] for c in sample if c["close"] > c["open"])
    sell_est = sum(c["volume"] for c in sample if c["close"] < c["open"])
    total = buy_est + sell_est
    if total <= 0:
        return 0.0, 0.0, "Sin datos suficientes"

    buy_pct = 100.0 * buy_est / total
    sell_pct = 100.0 * sell_est / total
    avg_volume = sum(c["volume"] for c in sample) / len(sample)
    recent_volume = sum(c["volume"] for c in sample[-5:]) / min(5, len(sample))
    relative = recent_volume / avg_volume if avg_volume > 0 else 1.0

    if relative < 0.70:
        activity = "BAJA"
    elif relative > 1.30:
        activity = "ALTA"
    else:
        activity = "NORMAL"

    return buy_pct, sell_pct, activity


def calculate_levels(candles, side):
    closes = [c["close"] for c in candles]
    ema8 = ema_series(closes, EMA_FAST)[-1]
    ema13 = ema_series(closes, EMA_SLOW)[-1]
    atr = atr_series(candles)[-1]
    if ema8 is None or ema13 is None or atr is None or atr <= 0:
        raise RuntimeError("No se pudieron calcular EMA/ATR")

    # Entrada sugerida: punto medio de EMA 8 y EMA 13.
    entry = (ema8 + ema13) / 2.0
    recent = candles[-SWING_LOOKBACK:]
    if side == "SHORT":
        swing = max(c["high"] for c in recent)
        stop = max(swing + 0.20 * atr, entry + 0.50 * atr)
        risk = stop - entry
        target = entry - RR_RATIO * risk
    else:
        swing = min(c["low"] for c in recent)
        stop = min(swing - 0.20 * atr, entry - 0.50 * atr)
        risk = entry - stop
        target = entry + RR_RATIO * risk

    if risk <= 0:
        raise RuntimeError("Distancia de riesgo inválida")
    return {
        "entry": entry, "stop": stop, "target": target,
        "risk": risk, "ema8": ema8, "ema13": ema13, "atr": atr,
    }


def make_chart(symbol, side, candles, levels, rsi1h, rsi5m, buy_pct, sell_pct, activity, plus_di, minus_di, adx, adx_strength, adx_dominant, adx_alignment):
    view = candles[-45:]
    fig, ax = plt.subplots(figsize=(12, 7))
    x = list(range(len(view)))
    width = 0.62
    for i, c in enumerate(view):
        up = c["close"] >= c["open"]
        color = "#16a34a" if up else "#dc2626"
        lower = min(c["open"], c["close"])
        height = max(abs(c["close"] - c["open"]), levels["entry"] * 0.00001)
        ax.vlines(i, c["low"], c["high"], color=color, linewidth=1.1)
        ax.add_patch(Rectangle((i - width / 2, lower), width, height,
                               facecolor=color, edgecolor=color, alpha=0.85))

    closes = [c["close"] for c in candles]
    e8 = ema_series(closes, EMA_FAST)[-len(view):]
    e13 = ema_series(closes, EMA_SLOW)[-len(view):]
    ax.plot(x, e8, label="EMA 8", linewidth=1.5, color="#2563eb")
    ax.plot(x, e13, label="EMA 13", linewidth=1.5, color="#f59e0b")

    entry, stop, target = levels["entry"], levels["stop"], levels["target"]
    ax.axhline(entry, linestyle="--", linewidth=1.8, color="#2563eb", label=f"ENTRADA {entry:.8g}")
    ax.axhline(stop, linestyle="--", linewidth=1.8, color="#dc2626", label=f"STOP LOSS {stop:.8g}")
    ax.axhline(target, linestyle="--", linewidth=1.8, color="#16a34a", label=f"TAKE PROFIT {target:.8g}")

    ax.set_title(f"PARFAN TRADING ENGINE | {symbol} | {side}", fontsize=15, weight="bold")
    ax.set_ylabel("Precio (USDT)")
    ax.grid(alpha=0.20)
    ax.legend(loc="best", fontsize=9)
    fig.text(
        0.08, 0.02,
        f"RSI 1H: {rsi1h:.1f} | RSI 5M: {rsi5m:.1f} | "
        f"EMA8: {levels['ema8']:.8g} | EMA13: {levels['ema13']:.8g}\n"
        f"Volumen estimado en velas 5M: compra {buy_pct:.1f}% / venta {sell_pct:.1f}% | "
        f"actividad reciente: {activity}\n"
        f"ADX(14): {adx:.1f} ({adx_strength}) | +DI: {plus_di:.1f} | -DI: {minus_di:.1f} | {adx_dominant} | DMI: {adx_alignment}\n"
        "Compra/venta estimada por dirección de vela; NO es volumen agresor real. R:R 1:4. Entrada no ejecutada.",
        fontsize=8
    )
    fig.tight_layout(rect=[0, 0.10, 1, 1])
    fig.savefig(CHART_FILE, dpi=160)
    plt.close(fig)


def send_signal(symbol, side, candles, rsi1h, rsi5m):
    levels = calculate_levels(candles, side)
    buy_pct, sell_pct, activity = volume_pressure(candles)
    plus_di, minus_di, adx = dmi_adx(candles, 14)
    adx_strength, adx_dominant, adx_alignment = adx_interpretation(plus_di, minus_di, adx, side)
    if side == "SHORT":
        pressure_note = (
            "Presión compradora estimada baja: posible pérdida de impulso comprador."
            if buy_pct < 40 else
            "La presión compradora estimada no es baja."
        )
    else:
        pressure_note = (
            "Presión vendedora estimada baja: posible pérdida de impulso vendedor."
            if sell_pct < 40 else
            "La presión vendedora estimada no es baja."
        )

    make_chart(symbol, side, candles, levels, rsi1h, rsi5m, buy_pct, sell_pct, activity, plus_di, minus_di, adx, adx_strength, adx_dominant, adx_alignment)
    caption = (
        f"PARFAN | SEÑAL {side}\n{symbol}\n"
        f"Entrada sugerida: {levels['entry']:.8g} USDT\n"
        f"Stop Loss: {levels['stop']:.8g} USDT\n"
        f"Take Profit: {levels['target']:.8g} USDT\n"
        f"Riesgo/beneficio: 1:4\n"
        f"RSI 1H: {rsi1h:.2f} | RSI 5M: {rsi5m:.2f}\n"
        f"Volumen estimado 5M: compra {buy_pct:.1f}% / venta {sell_pct:.1f}% ({activity})\n"
        f"ADX(14): {adx:.1f} | +DI: {plus_di:.1f} | -DI: {minus_di:.1f}\n"
        f"Fuerza: {adx_strength} | Dominio: {adx_dominant}\n"
        f"DMI para {side}: {adx_alignment}\n"
        f"{pressure_note}\n\n"
        "Revisá RSI 1M y decidí manualmente si entrar. No se ejecutan órdenes. "
        "Los niveles son estimaciones técnicas, no garantías."
    )
    telegram_request("sendPhoto", {"caption": caption}, CHART_FILE)


def send_demo_example():
    """Envía una imagen ilustrativa de BTC-USDT; nunca ejecuta órdenes."""
    symbol = "BTC-USDT"
    side = "LONG"

    h1 = get_candles(symbol, "1h", 180)
    m5 = get_candles(symbol, "5m", 250)

    rsi1h_values = rsi_series([c["close"] for c in h1])
    rsi5m_values = rsi_series([c["close"] for c in m5])
    rsi1h = rsi1h_values[-1]
    rsi5m = rsi5m_values[-1]

    if rsi1h is None or rsi5m is None:
        raise RuntimeError("No hay datos suficientes para la DEMO")

    levels = calculate_levels(m5, side)
    buy_pct, sell_pct, activity = volume_pressure(m5)
    plus_di, minus_di, adx = dmi_adx(m5, 14)
    strength, dominant, alignment = adx_interpretation(
        plus_di, minus_di, adx, side
    )

    make_chart(
        "BTC-USDT | DEMO", side, m5, levels, rsi1h, rsi5m,
        buy_pct, sell_pct, activity, plus_di, minus_di, adx,
        strength, dominant, alignment
    )

    caption = (
        "PARFAN TRADING ENGINE | DEMOSTRACIÓN\n"
        "BTC-USDT | LONG DE EJEMPLO\n\n"
        f"Entrada ilustrativa: {levels['entry']:.8g} USDT\n"
        f"Stop Loss: {levels['stop']:.8g} USDT\n"
        f"Take Profit: {levels['target']:.8g} USDT\n"
        "Relación riesgo/beneficio: 1:4\n\n"
        f"RSI 1H: {rsi1h:.2f} | RSI 5M: {rsi5m:.2f}\n"
        f"ADX: {adx:.1f} | +DI: {plus_di:.1f} | -DI: {minus_di:.1f}\n"
        f"Fuerza: {strength} | Dominio: {dominant}\n"
        f"DMI para LONG: {alignment}\n"
        f"Volumen estimado 5M: compra {buy_pct:.1f}% / venta {sell_pct:.1f}% ({activity})\n\n"
        "ESTA ES UNA DEMOSTRACIÓN, NO UNA SEÑAL REAL.\n"
        "No ejecutar esta operación. No se envían órdenes."
    )
    telegram_request("sendPhoto", {"caption": caption}, CHART_FILE)
    print("Imagen DEMO BTC-USDT enviada a Telegram.")


def process_symbol(symbol, state):
    key = f"{symbol}_sequence"
    seq = state.get(key, {"stage": 0})
    stage = int(seq.get("stage", 0))

    # Luego de una señal 5M, esperar que RSI 1H vuelva a zona neutral para rearmar.
    if stage == 2:
        h1 = get_candles(symbol, "1h", 180)
        current_rsi = rsi_series([c["close"] for c in h1])[-1]
        if current_rsi is not None and LONG_RSI_1H < current_rsi < SHORT_RSI_1H:
            state[key] = {"stage": 0}
            print(f"{symbol}: secuencia rearmada.")
        return

    # Etapa 1: RSI 1H activa dirección.
    if stage == 0:
        h1 = get_candles(symbol, "1h", 180)
        rsi1h = rsi_series([c["close"] for c in h1])[-1]
        if rsi1h is None:
            return
        if rsi1h >= SHORT_RSI_1H:
            side, threshold, direction = "SHORT", SHORT_RSI_5M, "above"
        elif rsi1h <= LONG_RSI_1H:
            side, threshold, direction = "LONG", LONG_RSI_5M, "below"
        else:
            return

        h1_close = candle_close_ms(h1[-1], "1h")
        telegram_message(
            f"PARFAN | FILTRO 1/2 - {side}\n{symbol}\n"
            f"RSI 1H: {rsi1h:.2f}\n"
            "Filtro 1H activado. Esperando confirmación RSI 5M."

          )
        state[key] = {
            "stage": 1,
            "side": side,
            "h1_close_ms": h1_close,
            "last_m5_checked_ms": h1_close,
            "threshold_5m": threshold,
            "direction": direction,
            "rsi1h": rsi1h,
        }
        print(f"{symbol}: filtro 1H {side} activado.")
        return

    # Etapa 2: RSI 5M confirma.
    if stage == 1:
        m5 = get_candles(symbol, "5m", 250)
        values = rsi_series([c["close"] for c in m5])

        hit_candle, hit_rsi = find_new_threshold(
            m5,
            values,
            "5m",
            seq["h1_close_ms"],
            seq.get("last_m5_checked_ms", 0),
            seq["threshold_5m"],
            seq["side"]
        )

        seq["last_m5_checked_ms"] = max(
            seq.get("last_m5_checked_ms", 0),
            candle_close_ms(m5[-1], "5m")
        )

        if hit_candle is not None:
            send_signal(
                symbol,
                seq["side"],
                m5,
                seq["rsi1h"],
                hit_rsi
            )
            state[key] = {
                "stage": 2,
                "side": seq["side"],
                "signal_time_ms": candle_close_ms(hit_candle, "5m")
            }
            print(f"{symbol}: señal {seq['side']} enviada.")
        else:
            state[key] = seq


def main():
    for required in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        if not os.getenv(required):
            raise RuntimeError(f"Falta el secreto {required}")

    state = load_state()

    if not state.get("demo_btc_sent"):
        try:
            send_demo_example()
            state["demo_btc_sent"] = True
            save_state(state)
        except Exception as error:
            print(f"ERROR DEMO BTC-USDT: {error}")

    if not state.get("telegram_test_sent"):
        telegram_message(
            "PARFAN TRADING ENGINE\n"
            "Conexión con Telegram funcionando correctamente."
        )
        state["telegram_test_sent"] = True
        save_state(state)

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
            "PARFAN | ERRORES DE ANÁLISIS\n" + "\n".join(errors)
        )


if __name__ == "__main__":
    main()
