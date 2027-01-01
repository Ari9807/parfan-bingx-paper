# -*- coding: utf-8 -*-
"""
PARFAN TRADING ENGINE
Alertas gráficos para Telegram. NO ejecuta operaciones en BingX.

Filtros:
- RSI 1H >= 75: prepara SHORT; RSI 1H <= 25: prepara LONG.
- RSI 5M confirma el mismo extremo.
- RSI 1M se muestra como referencia para la decisión manual.
- EMA 8/13, ADX + DMI(14), presión estimada por volumen.
- R:R fijo 1:4. Riesgo configurado mostrado: 0,5% por operación.
"""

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
from matplotlib.patches import Rectangle, FancyBboxPatch
from matplotlib import patheffects

# ---------------- CONFIGURACIÓN ----------------

SYMBOLS = [
    "BTC-USDT", "ETH-USDT", "BNB-USDT", "XRP-USDT",
    "SOL-USDT", "LINK-USDT", "ADA-USDT", "AVAX-USDT",
    "DOGE-USDT", "HYPE-USDT", "TAO-USDT",
    "LTC-USDT", "ENA-USDT", "WLD-USDT", "NEAR-USDT",
    "AAVE-USDT", "SUI-USDT", "STRK-USDT",
    "ARB-USDT", "INJ-USDT"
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
RISK_PERCENT = 0.5
VOLUME_LOOKBACK = 20

INTERVAL_MS = {"1m": 60_000, "5m": 300_000, "1h": 3_600_000}
LAST_REQUEST_TIME = 0.0
REQUEST_INTERVAL_SECONDS = 12.0
MAX_REQUEST_ATTEMPTS = 4

# Paleta de la tarjeta
BG = "#050b14"
PANEL = "#071522"
BLUE = "#00baff"
CYAN = "#24d8ff"
WHITE = "#f2f7ff"
MUTED = "#a9bdcf"
RED = "#ff343d"
GREEN = "#43f542"
ORANGE = "#ff9d16"


# ---------------- DATOS BINGX ----------------
def http_json(url):
    global LAST_REQUEST_TIME
    for attempt in range(MAX_REQUEST_ATTEMPTS):
        wait = REQUEST_INTERVAL_SECONDS - (time.monotonic() - LAST_REQUEST_TIME)
        if wait > 0:
            time.sleep(wait)
        request = urllib.request.Request(
            url, headers={"User-Agent": "ParfanTradingEngine/3.0"}
        )
        retry_after = None
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                raw = response.read().decode("utf-8")
            LAST_REQUEST_TIME = time.monotonic()
            result = json.loads(raw)
            if result.get("code") == 0:
                return result.get("data", [])
            error_text = f"BingX {result.get('code')}: {result.get('msg', 'Error')}"
            # 109500 es un fallo temporal del servicio de cotizaciones.
            # Reintentar igual que los errores transitorios de BingX en vez
            # de abandonar el símbolo al primer intento.
            transient_codes = {"100410", "109500"}
            if str(result.get("code")) not in transient_codes:
                raise RuntimeError(error_text)
        except urllib.error.HTTPError as error:
            LAST_REQUEST_TIME = time.monotonic()
            retry_after = error.headers.get("Retry-After")
            if error.code not in (418, 429):
                raise
            error_text = f"HTTP {error.code}: límite de solicitudes BingX"
        except (urllib.error.URLError, TimeoutError) as error:
            LAST_REQUEST_TIME = time.monotonic()
            error_text = f"Error de conexión BingX: {error}"

        if attempt == MAX_REQUEST_ATTEMPTS - 1:
            raise RuntimeError(f"{error_text}. Se agotaron los reintentos.")
        delay = 30 * (2 ** attempt)
        try:
            if retry_after:
                delay = max(delay, int(retry_after))
        except (ValueError, TypeError):
            pass
        print(f"{error_text}. Reintento en {delay}s.")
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


# ---------------- INDICADORES ----------------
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
            tr = max(c["high"] - c["low"], abs(c["high"] - prev),
                     abs(c["low"] - prev))
        trs.append(tr)
    return ema_series(trs, period)


def dmi_adx(candles, period=14):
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


def volume_pressure(candles):
    sample = candles[-VOLUME_LOOKBACK:]
    buy = sum(c["volume"] for c in sample if c["close"] > c["open"])
    sell = sum(c["volume"] for c in sample if c["close"] < c["open"])
    total = buy + sell
    if total <= 0:
        return 0.0, 0.0, "SIN DATOS"
    buy_pct = 100 * buy / total
    sell_pct = 100 * sell / total
    avg_volume = sum(c["volume"] for c in sample) / len(sample)
    recent_volume = sum(c["volume"] for c in sample[-5:]) / min(5, len(sample))
    relative = recent_volume / avg_volume if avg_volume else 1.0
    activity = "BAJA" if relative < 0.70 else ("ALTA" if relative > 1.30 else "NORMAL")
    return buy_pct, sell_pct, activity


def calculate_levels(candles, side):
    closes = [c["close"] for c in candles]
    ema8 = ema_series(closes, EMA_FAST)[-1]
    ema13 = ema_series(closes, EMA_SLOW)[-1]
    atr = atr_series(candles)[-1]
    if ema8 is None or ema13 is None or atr is None or atr <= 0:
        raise RuntimeError("No se pudieron calcular EMA/ATR")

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
        "entry": entry, "stop": stop, "target": target, "risk": risk,
        "ema8": ema8, "ema13": ema13, "atr": atr,
    }


def fmt_price(value):
    return f"{value:,.8f}".rstrip("0").rstrip(".")


def add_panel(ax, x, y, w, h, title=None):
    panel = FancyBboxPatch(
        (x, y), w, h, boxstyle="round,pad=0.012,rounding_size=0.025",
        transform=ax.transAxes, facecolor=PANEL, edgecolor=BLUE,
        linewidth=1.2, alpha=0.98
    )
    ax.add_patch(panel)
    if title:
        ax.text(x + 0.025, y + h - 0.055, title, transform=ax.transAxes,
                color=WHITE, fontsize=10, fontweight="bold", va="center")


# ---------------- TARJETA GRÁFICA ----------------

def make_chart(symbol, side, candles, levels, rsi1h, rsi5m, rsi1m,
               buy_pct, sell_pct, activity, plus_di, minus_di, adx):
    view = candles[-42:]
    side_color = RED if side == "SHORT" else GREEN
    side_label = "▼  SHORT" if side == "SHORT" else "▲  LONG"

    fig = plt.figure(figsize=(9, 16), facecolor=BG)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_facecolor(BG)
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")

    def card(x, y, w, h, color=BLUE):
        ax.add_patch(FancyBboxPatch(
            (x, y), w, h,
            boxstyle="round,pad=0.008,rounding_size=0.018",
            transform=ax.transAxes,
            facecolor=PANEL, edgecolor=color,
            linewidth=1.5, alpha=0.98
        ))

    def txt(x, y, value, size=12, color=WHITE, bold=False,
            align="left"):
        ax.text(x, y, value, transform=ax.transAxes,
                color=color, fontsize=size,
                fontweight="bold" if bold else "normal",
                ha=align, va="center")

    # Encabezado
    card(0.04, 0.925, 0.92, 0.055, CYAN)
    txt(0.50, 0.952, "SEÑAL CONFIRMADA  ✓", 21, WHITE, True, "center")
    txt(0.50, 0.902, "RSI 1H + RSI 5M", 19, CYAN, True, "center")

    # Símbolo
    card(0.04, 0.835, 0.92, 0.055, BLUE)
    txt(0.50, 0.865, symbol, 27, WHITE, True, "center")
    txt(0.50, 0.843, "FUTUROS PERPETUOS", 11, MUTED, False, "center")

    # Dirección
    card(0.12, 0.765, 0.76, 0.060, side_color)
    txt(0.50, 0.795, side_label, 34, side_color, True, "center")

    # Niveles de operación
    card(0.04, 0.690, 0.48, 0.065, CYAN)
    txt(0.09, 0.730, "ENTRADA", 15, WHITE, True)
    txt(0.09, 0.704, f"{levels['entry']:.3f}", 27, WHITE, True)
    txt(0.45, 0.704, "USDT", 11, WHITE, True, "right")

    card(0.04, 0.610, 0.48, 0.065, RED)
    txt(0.09, 0.650, "STOP LOSS", 15, RED, True)
    txt(0.09, 0.624, f"{levels['stop']:.3f}", 27, WHITE, True)
    txt(0.45, 0.624, "USDT", 11, WHITE, True, "right")

    card(0.04, 0.530, 0.48, 0.065, GREEN)
    txt(0.09, 0.570, "TAKE PROFIT", 15, GREEN, True)
    txt(0.09, 0.544, f"{levels['target']:.3f}", 27, WHITE, True)
    txt(0.45, 0.544, "USDT", 11, WHITE, True, "right")

    # Gráfico de velas y EMA
    card(0.55, 0.530, 0.41, 0.225, CYAN)
    chart = fig.add_axes([0.585, 0.565, 0.34, 0.145])
    chart.set_facecolor("#030a12")

    for spine in chart.spines.values():
        spine.set_color("#16415d")

    chart.grid(color="#183044", alpha=0.45, linewidth=0.6)
    x = list(range(len(view)))
    width = 0.58

    for i, candle in enumerate(view):
        up = candle["close"] >= candle["open"]
        color = "#10c994" if up else "#f0444d"
        lower = min(candle["open"], candle["close"])
        height = max(
            abs(candle["close"] - candle["open"]),
            levels["entry"] * 0.000002
        )
        chart.vlines(i, candle["low"], candle["high"],
                     color=color, linewidth=1.0)
        chart.add_patch(Rectangle(
            (i - width / 2, lower), width, height,
            facecolor=color, edgecolor=color, linewidth=0.5
        ))

    closes = [c["close"] for c in candles]
    e8 = ema_series(closes, EMA_FAST)[-len(view):]
    e13 = ema_series(closes, EMA_SLOW)[-len(view):]

    chart.plot(x, e8, color=CYAN, linewidth=1.7, label="EMA 8")
    chart.plot(x, e13, color=ORANGE, linewidth=1.7, label="EMA 13")
    chart.tick_params(colors=MUTED, labelsize=6)
    chart.set_xticks([])
    chart.set_yticklabels([])
    chart.legend(loc="upper left", fontsize=7,
                 facecolor="#071522", labelcolor=WHITE,
                 framealpha=0.8)

    # Riesgo y beneficio
    card(0.55, 0.455, 0.41, 0.055, ORANGE)
    txt(0.755, 0.492, "RIESGO / BENEFICIO", 13, WHITE, True, "center")
    txt(0.755, 0.468, "1 : 4", 25, ORANGE, True, "center")

    card(0.55, 0.390, 0.41, 0.045, CYAN)
    txt(0.755, 0.412, "RIESGO POR OPERACIÓN: 0,5%",
        12, CYAN, True, "center")

    # Indicadores
    card(0.04, 0.270, 0.29, 0.095, CYAN)
    txt(0.185, 0.342, "RSI (14)", 15, WHITE, True, "center")
    txt(0.075, 0.312, f"1H: {rsi1h:.1f}", 17, CYAN, True)
    txt(0.075, 0.285, f"5M: {rsi5m:.1f}", 17, CYAN, True)

    card(0.355, 0.270, 0.29, 0.095, CYAN)
    strength = "DÉBIL" if adx < 20 else (
        "EN DESARROLLO" if adx < 25 else "FUERTE"
    )
    dominant = "COMPRADORES" if plus_di > minus_di else "VENDEDORES"
    txt(0.50, 0.342, f"ADX: {adx:.1f}", 15, WHITE, True, "center")
    txt(0.50, 0.312, strength, 12, CYAN, True, "center")
    txt(0.50, 0.285, f"+DI {plus_di:.1f} / -DI {minus_di:.1f}",
        11, WHITE, True, "center")

    card(0.67, 0.270, 0.29, 0.095, CYAN)
    txt(0.815, 0.342, "VOLUMEN", 15, WHITE, True, "center")
    txt(0.69, 0.312, f"COMPRA: {buy_pct:.1f}%",
        12, GREEN, True)
    txt(0.69, 0.285, f"VENTA: {sell_pct:.1f}%",
        12, RED, True)

    # Análisis
    card(0.04, 0.105, 0.92, 0.140, CYAN)
    txt(0.08, 0.222, "ANÁLISIS", 18, WHITE, True)

    if side == "SHORT":
        rsi_note = "Sobrecompra confirmada en 1H y 5M."
        dmi_note = (
            "El DMI confirma dominio vendedor."
            if minus_di > plus_di
            else "El DMI todavía no confirma dominio vendedor."
        )
        pressure_note = (
            "Compradores con baja participación estimada."
            if buy_pct < 40
            else "La presión compradora estimada no es baja."
        )
    else:
        rsi_note = "Sobreventa confirmada en 1H y 5M."
        dmi_note = (
            "El DMI confirma dominio comprador."
            if plus_di > minus_di
            else "El DMI todavía no confirma dominio comprador."
        )
        pressure_note = (
            "Vendedores con baja participación estimada."
            if sell_pct < 40
            else "La presión vendedora estimada no es baja."
        )

    txt(0.08, 0.190, rsi_note, 12, WHITE)
    txt(0.08, 0.160, f"ADX {adx:.1f}: tendencia {strength.lower()}.",
        11, WHITE)
    txt(0.08, 0.135, dmi_note, 10, WHITE)
    txt(0.08, 0.115, pressure_note, 10, MUTED)

    # RSI de un minuto
    card(0.055, 0.045, 0.89, 0.040, CYAN)
    txt(0.50, 0.065,
        f"RSI 1M ACTUAL: {rsi1m:.1f}  |  REVISAR ANTES DE DECIDIR",
        12, CYAN, True, "center")

    txt(0.50, 0.020,
        "Señal informativa. El bot NO ejecuta órdenes.",
        9, MUTED, False, "center")

    fig.savefig(CHART_FILE, dpi=180, facecolor=BG)
    plt.close(fig)

                   # ---------------- TELEGRAM Y ESTADO ----------------
def telegram_request(method, fields=None, photo_path=None):
    token = os.environ["TELEGRAM_BOT_TOKEN"].strip()
    chat_id = os.environ["TELEGRAM_CHAT_ID"].strip()
    url = f"https://api.telegram.org/bot{token}/{method}"

    if photo_path:
        boundary = "----ParfanBoundary7MA4YWxkTrZu0gW"
        chunks = []

        def add_field(name, value):
            chunks.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
            )

        add_field("chat_id", chat_id)
        for name, value in (fields or {}).items():
            add_field(name, value)
        filename = os.path.basename(photo_path)
        chunks.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="{filename}"\r\nContent-Type: image/png\r\n\r\n'.encode()
        )
        with open(photo_path, "rb") as f:
            chunks.append(f.read())
        chunks.append(f"\r\n--{boundary}--\r\n".encode())
        request = urllib.request.Request(
            url, data=b"".join(chunks),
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


def candle_close_ms(candle, interval):
    return candle["time"] + INTERVAL_MS[interval]


def find_new_threshold(candles, values, interval, after_ms, last_checked_ms,
                       threshold, side):
    for candle, rsi in zip(candles, values):
        close_ms = candle_close_ms(candle, interval)
        if close_ms <= max(after_ms, last_checked_ms) or rsi is None:
            continue
        if (side == "SHORT" and rsi >= threshold) or (side == "LONG" and rsi <= threshold):
            return candle, rsi
    return None, None


# ---------------- SEÑALES ----------------
def send_signal(symbol, side, candles5m, rsi1h, rsi5m):
    # RSI 1M se informa para revisión manual; no habilita ni ejecuta entradas.
    candles1m = get_candles(symbol, "1m", 180)
    rsi1m = rsi_series([c["close"] for c in candles1m])[-1]
    if rsi1m is None:
        rsi1m = 50.0

    levels = calculate_levels(candles5m, side)
    buy_pct, sell_pct, activity = volume_pressure(candles5m)
    plus_di, minus_di, adx = dmi_adx(candles5m, 14)

    make_chart(symbol, side, candles5m, levels, rsi1h, rsi5m, rsi1m,
               buy_pct, sell_pct, activity, plus_di, minus_di, adx)

    caption = (
        f"PARFAN TRADING ENGINE | SEÑAL {side}\n"
        f"{symbol}\n"
        f"Entrada: {fmt_price(levels['entry'])} USDT\n"
        f"Stop Loss: {fmt_price(levels['stop'])} USDT\n"
        f"Take Profit: {fmt_price(levels['target'])} USDT\n"
        "Riesgo/beneficio: 1:4 | Riesgo configurado: 0,5%\n"
        f"RSI 1H: {rsi1h:.2f} | RSI 5M: {rsi5m:.2f} | RSI 1M: {rsi1m:.2f}\n"
        f"ADX: {adx:.1f} | +DI: {plus_di:.1f} | -DI: {minus_di:.1f}\n"
        f"Volumen estimado: compra {buy_pct:.1f}% / venta {sell_pct:.1f}% ({activity})\n\n"
        "Revisá RSI 1M y decidí manualmente. No se ejecutan órdenes.\n"
        "El volumen comprador/vendedor es una estimación por dirección de vela, no flujo agresor real."
    )
    telegram_request("sendPhoto", {"caption": caption}, CHART_FILE)


def process_symbol(symbol, state):
    key = f"{symbol}_sequence"
    seq = state.get(key, {"stage": 0})
    stage = int(seq.get("stage", 0))

    if stage == 2:
        h1 = get_candles(symbol, "1h", 180)
        current_rsi = rsi_series([c["close"] for c in h1])[-1]
        if current_rsi is not None and LONG_RSI_1H < current_rsi < SHORT_RSI_1H:
            state[key] = {"stage": 0}
            print(f"{symbol}: secuencia rearmada.")
        return

    if stage == 0:
        h1 = get_candles(symbol, "1h", 180)
        rsi1h = rsi_series([c["close"] for c in h1])[-1]
        if rsi1h is None:
            return
        if rsi1h >= SHORT_RSI_1H:
            side, threshold = "SHORT", SHORT_RSI_5M
        elif rsi1h <= LONG_RSI_1H:
            side, threshold = "LONG", LONG_RSI_5M
        else:
            return

        h1_close = candle_close_ms(h1[-1], "1h")
        telegram_message(
            f"PARFAN | FILTRO 1/2 - {side}\n{symbol}\n"
            f"RSI 1H: {rsi1h:.2f}\n"
            "Filtro 1H activado. Esperando confirmación RSI 5M."
        )
        state[key] = {
            "stage": 1, "side": side, "h1_close_ms": h1_close,
            "last_m5_checked_ms": h1_close, "threshold_5m": threshold,
            "rsi1h": rsi1h,
        }
        return

    if stage == 1:
        m5 = get_candles(symbol, "5m", 250)
        values = rsi_series([c["close"] for c in m5])
        hit_candle, hit_rsi = find_new_threshold(
            m5, values, "5m", seq["h1_close_ms"],
            seq.get("last_m5_checked_ms", 0), seq["threshold_5m"], seq["side"]
        )
        seq["last_m5_checked_ms"] = max(
            seq.get("last_m5_checked_ms", 0), candle_close_ms(m5[-1], "5m")
        )
        if hit_candle is not None:
            send_signal(symbol, seq["side"], m5, seq["rsi1h"], hit_rsi)
            state[key] = {
                "stage": 2, "side": seq["side"],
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
        
    errors = []
    successful = []

    for symbol in SYMBOLS:
        try:
            print(f"Analizando {symbol}...")
            process_symbol(symbol, state)
            successful.append(symbol)
        except Exception as error:
            errors.append(f"{symbol}: {error}")
            print(f"ERROR {symbol}: {error}")

    save_state(state)

    print("\n========== RESUMEN DE ANÁLISIS ==========")
    print(f"Correctos: {len(successful)}/{len(SYMBOLS)}")
    print("Pares correctos: " + (", ".join(successful) if successful else "ninguno"))
    print(f"Fallidos: {len(errors)}/{len(SYMBOLS)}")

    if errors:
        print("Detalle de fallos: " + " | ".join(errors))
        telegram_message("PARFAN | ERRORES DE ANÁLISIS\n" + "\n".join(errors))

    print("=========================================")

def test_telegram_photo():
    fig, ax = plt.subplots(figsize=(8, 12), facecolor=BG)
    ax.set_facecolor(BG)
    ax.text(0.5, 0.65, "PARFAN", color=WHITE,
            fontsize=30, fontweight="bold", ha="center")
    ax.text(0.5, 0.50, "PRUEBA DE IMAGEN", color=CYAN,
            fontsize=20, ha="center")
    ax.text(0.5, 0.35, "Telegram conectado correctamente",
            color=WHITE, fontsize=12, ha="center")
    ax.axis("off")
    fig.savefig(CHART_FILE, dpi=120, facecolor=BG)
    plt.close(fig)

    telegram_request(
        "sendPhoto",
        {"caption": "PARFAN | Prueba de imagen. Sin señal operativa."},
        CHART_FILE
)
if __name__ == "__main__":
    main()
