# Solicitud de prueba manual M5/M15: mantener filtro de estructura direccional.
# Diseño aprobado: cartel de tendencia elevado, BOS/CHoCH con trazado estructural.
# -*- coding: utf-8 -*-
"""Parfan BTC Trend Analyzer — BTC-USDT / M1, M5, M15, H1.
Analisis informativo. Solo velas cerradas. No ejecuta operaciones.
Envía cuatro imágenes verticales 3:4 (una por temporalidad) a Telegram.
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
from matplotlib.ticker import FuncFormatter

BASE_URL = "https://open-api.bingx.com"
KLINES_PATH = "/openApi/swap/v3/quote/klines"
SYMBOL = "BTC-USDT"
TIMEFRAMES = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "1h": 3_600_000}
STATE_FILE = "btc_trend_state.json"
CHART_FILES = {tf: f"parfan_btc_{tf}.png" for tf in TIMEFRAMES}
EMA_FAST, EMA_SLOW = 20, 50
RSI_PERIOD, ADX_PERIOD = 14, 14
ADX_MIN = 18.0
SLOPE_MIN_PERCENT = 0.08
PIVOT_LEFT, PIVOT_RIGHT = 3, 3
CHART_CANDLES = 100
TIMEOUT = 25
LOCAL_TZ = timezone(timedelta(hours=-3))


def bingx_get(url):
    last_error = "error desconocido"
    # Reintenta también los límites de frecuencia informados dentro del JSON
    # de BingX (100410), no solo los HTTP 418/429.
    for attempt in range(5):
        req = urllib.request.Request(url, headers={"User-Agent": "ParfanBTCTrendAnalyzer/2.0"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
                payload = json.loads(response.read().decode("utf-8"))
            code = payload.get("code")
            if code == 0:
                return payload.get("data", [])
            last_error = f"BingX {code}: {payload.get('msg', 'Error')}"
            if str(code) not in ("100410", "100429", "429"):
                raise RuntimeError(last_error)
        except urllib.error.HTTPError as exc:
            last_error = f"HTTP {exc.code}: {exc.reason}"
            if exc.code not in (418, 429) and exc.code < 500:
                raise RuntimeError(last_error) from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            last_error = str(exc)
        if attempt < 4:
            # Backoff progresivo para dar tiempo a que se libere el límite.
            delay = (5, 10, 20, 30)[attempt]
            print(f"BingX limit/error: {last_error}. Reintento en {delay}s.")
            time.sleep(delay)
    raise RuntimeError(f"No se pudo consultar BingX tras 5 intentos: {last_error}")


def get_candles(interval, interval_ms, limit=250):
    query = urllib.parse.urlencode({"symbol": SYMBOL, "interval": interval, "limit": limit})
    rows = bingx_get(f"{BASE_URL}{KLINES_PATH}?{query}")
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    by_time = {}
    for row in rows:
        if isinstance(row, dict):
            ts = int(row.get("time", row.get("openTime", 0)))
            candle = {"time": ts, "open": float(row["open"]), "high": float(row["high"]),
                      "low": float(row["low"]), "close": float(row["close"]),
                      "volume": float(row.get("volume", 0) or 0)}
            close_time = ts + interval_ms
        else:
            ts = int(row[0])
            candle = {"time": ts, "open": float(row[1]), "high": float(row[2]),
                      "low": float(row[3]), "close": float(row[4]),
                      "volume": float(row[5]) if len(row) > 5 else 0.0}
            close_time = int(row[6]) + 1 if len(row) > 6 else ts + interval_ms
        if close_time <= now_ms:
            by_time[ts] = candle
    data = [by_time[t] for t in sorted(by_time)]
    if len(data) < 100:
        raise RuntimeError(f"Velas cerradas insuficientes en {interval}: {len(data)}")
    return data


def ema(values, period):
    if len(values) < period:
        raise ValueError("Datos insuficientes para EMA")
    alpha = 2.0 / (period + 1.0)
    out = [sum(values[:period]) / period]
    for value in values[period:]:
        out.append(alpha * value + (1.0 - alpha) * out[-1])
    return out


def adx(candles, period=ADX_PERIOD):
    tr, plus_dm, minus_dm = [], [], []
    for i in range(1, len(candles)):
        cur, prev = candles[i], candles[i - 1]
        up, down = cur["high"] - prev["high"], prev["low"] - cur["low"]
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        tr.append(max(cur["high"] - cur["low"], abs(cur["high"] - prev["close"]),
                      abs(cur["low"] - prev["close"])))

    def smooth(values):
        current = sum(values[:period])
        result = [current]
        for value in values[period:]:
            current = current - current / period + value
            result.append(current)
        return result

    tr_s, plus_s, minus_s = smooth(tr), smooth(plus_dm), smooth(minus_dm)
    dx = []
    for t, p, m in zip(tr_s, plus_s, minus_s):
        pdi, mdi = (100 * p / t if t else 0), (100 * m / t if t else 0)
        dx.append(100 * abs(pdi - mdi) / (pdi + mdi) if pdi + mdi else 0)
    current = sum(dx[:period]) / period
    for value in dx[period:]:
        current = (current * (period - 1) + value) / period
    return current


def find_pivots(data):
    highs, lows = [], []
    for i in range(PIVOT_LEFT, len(data) - PIVOT_RIGHT):
        h, lo = data[i]["high"], data[i]["low"]
        if all(h > data[j]["high"] for j in range(i-PIVOT_LEFT, i+PIVOT_RIGHT+1) if j != i):
            highs.append((i, h))
        if all(lo < data[j]["low"] for j in range(i-PIVOT_LEFT, i+PIVOT_RIGHT+1) if j != i):
            lows.append((i, lo))
    return highs, lows


def structure_analysis(data, reset_bos_on_choch=False, origin_before_broken_pivot=False):
    """Detecta rupturas con pivotes confirmados y conserva BOS/CHoCH recientes.

    El nivel de la linea BOS NO es el nivel roto: es el precio del pivot opuesto
    que inicia el impulso que termina rompiendo estructura. La linea nace en esa
    vela de origen y se prolonga hasta el borde derecho del grafico.
    """
    highs, lows = find_pivots(data)
    active_high = active_low = None
    used_highs, used_lows = set(), set()
    bias = "NEUTRAL"
    last_bos = None
    last_choch = None

    high_map = {i: p for i, p in highs}
    low_map = {i: p for i, p in lows}

    for i, candle in enumerate(data):
        confirmed_index = i - PIVOT_RIGHT
        if confirmed_index in high_map:
            active_high = (confirmed_index, high_map[confirmed_index])
        if confirmed_index in low_map:
            active_low = (confirmed_index, low_map[confirmed_index])

        close = candle["close"]
        broke_high = active_high and active_high[0] not in used_highs and close > active_high[1]
        broke_low = active_low and active_low[0] not in used_lows and close < active_low[1]

        # Si una vela excepcional rompe ambos extremos, se evita inventar direccion.
        if broke_high and broke_low:
            used_highs.add(active_high[0]); used_lows.add(active_low[0])
            continue

        if broke_high:
            pivot_i, broken_level = active_high
            origin = max((p for p in lows if p[0] < i), key=lambda x: x[0], default=None)
            event_type = "CHoCH" if bias == "BEARISH" else "BOS"
            event = {"type": event_type, "direction": "ALCISTA", "broken_level": broken_level,
                     "origin_index": origin[0] if origin else max(0, i-1),
                     "origin_price": origin[1] if origin else data[max(0, i-1)]["low"],
                     "pivot_index": pivot_i, "break_index": i, "time": candle["time"]}
            if event_type == "CHoCH":
                # En M1, anclar el BOS al último mínimo pivotado antes del
                # máximo cuya ruptura produjo el CHoCH (origen del impulso).
                if origin_before_broken_pivot:
                    impulse_origin = max((p for p in lows if p[0] < pivot_i),
                                         key=lambda x: x[0], default=None)
                    if impulse_origin:
                        event["origin_index"], event["origin_price"] = impulse_origin
                # El BOS visual de H1 debe señalar el origen del impulso alcista
                # que precedió a la ruptura bajista, no el máximo intermedio.
                if reset_bos_on_choch:
                    prior_high = max((p for p in highs if p[0] < pivot_i),
                                     key=lambda x: x[0], default=None)
                    impulse_origin = max(
                        (p for p in lows if prior_high and p[0] < prior_high[0]),
                        key=lambda x: x[0], default=None
                    )
                    if impulse_origin:
                        event["origin_index"], event["origin_price"] = impulse_origin
                last_choch = event
                if reset_bos_on_choch:
                    last_bos = None
            else:
                last_bos = event
            bias = "BULLISH"
            used_highs.add(pivot_i)

        elif broke_low:
            pivot_i, broken_level = active_low
            origin = max((p for p in highs if p[0] < i), key=lambda x: x[0], default=None)
            event_type = "CHoCH" if bias == "BULLISH" else "BOS"
            event = {"type": event_type, "direction": "BAJISTA", "broken_level": broken_level,
                     "origin_index": origin[0] if origin else max(0, i-1),
                     "origin_price": origin[1] if origin else data[max(0, i-1)]["high"],
                     "pivot_index": pivot_i, "break_index": i, "time": candle["time"]}
            if event_type == "CHoCH":
                # En M1, anclar el BOS al último máximo pivotado antes del
                # mínimo cuya ruptura produjo el CHoCH bajista.
                if origin_before_broken_pivot:
                    impulse_origin = max((p for p in highs if p[0] < pivot_i),
                                         key=lambda x: x[0], default=None)
                    if impulse_origin:
                        event["origin_index"], event["origin_price"] = impulse_origin
                # H1 bajista: el CHoCH rompe el ultimo minimo relevante.
                # El BOS asociado debe marcar el origen del impulso alcista
                # que llevó al precio hasta ese minimo: ultimo minimo pivotado
                # anterior al maximo pivotado que precede al nivel roto.
                if reset_bos_on_choch:
                    prior_high = max((p for p in highs if p[0] < pivot_i),
                                     key=lambda x: x[0], default=None)
                    impulse_origin = max(
                        (p for p in lows if prior_high and p[0] < prior_high[0]),
                        key=lambda x: x[0], default=None
                    )
                    if impulse_origin:
                        event["origin_index"], event["origin_price"] = impulse_origin
                last_choch = event
                if reset_bos_on_choch:
                    last_bos = None
            else:
                last_bos = event
            bias = "BEARISH"
            used_lows.add(pivot_i)

    # Evento solo si la ultima vela cerrada acaba de confirmar una ruptura.
    latest_event = None
    for candidate in (last_bos, last_choch):
        if candidate and candidate["break_index"] == len(data) - 1:
            latest_event = candidate
    return {"bias": bias, "highs": highs, "lows": lows,
            "last_bos": last_bos, "last_choch": last_choch, "event": latest_event}




def structure_analysis_m1(data):
    """M1: CHoCH corto entre pivote roto y vela de ruptura; BOS en origen protegido.

    La dirección previa se infiere por secuencia de swings (LH+LL o HH+HL).
    Un CHoCH alcista requiere cierre por encima del último máximo descendente.
    Su BOS asociado queda anclado al último mínimo pivotado anterior a ese máximo.
    El régimen alcista solo se invalida con cierre por debajo del mínimo protegido.
    """
    highs, lows = find_pivots(data)
    high_map = {i: p for i, p in highs}
    low_map = {i: p for i, p in lows}
    confirmed_highs, confirmed_lows = [], []
    active_high = active_low = None
    used_highs, used_lows = set(), set()
    bias = "NEUTRAL"
    protected_low = protected_high = None
    last_bos = last_choch = None

    def last_before(pivots, index):
        return max((p for p in pivots if p[0] < index),
                   key=lambda p: p[0], default=None)

    for i, candle in enumerate(data):
        confirmed_index = i - PIVOT_RIGHT
        if confirmed_index in high_map:
            active_high = (confirmed_index, high_map[confirmed_index])
            confirmed_highs.append(active_high)
        if confirmed_index in low_map:
            active_low = (confirmed_index, low_map[confirmed_index])
            confirmed_lows.append(active_low)

        # Reconocer el sesgo previo a partir de dos swings confirmados.
        if bias == "NEUTRAL" and len(confirmed_highs) >= 2 and len(confirmed_lows) >= 2:
            lower_highs = confirmed_highs[-1][1] < confirmed_highs[-2][1]
            lower_lows = confirmed_lows[-1][1] < confirmed_lows[-2][1]
            higher_highs = confirmed_highs[-1][1] > confirmed_highs[-2][1]
            higher_lows = confirmed_lows[-1][1] > confirmed_lows[-2][1]
            if lower_highs and lower_lows:
                bias = "BEARISH"
            elif higher_highs and higher_lows:
                bias = "BULLISH"
                protected_low = confirmed_lows[-1]

        close = candle["close"]

        if bias == "BEARISH":
            # La ruptura del último LH confirmado es el CHoCH alcista.
            if active_high and active_high[0] not in used_highs and close > active_high[1]:
                pivot_i, broken_level = active_high
                origin = last_before(lows, pivot_i)
                last_choch = {"type":"CHoCH","direction":"ALCISTA",
                    "broken_level":broken_level,
                    "origin_index":origin[0] if origin else max(0,i-1),
                    "origin_price":origin[1] if origin else data[max(0,i-1)]["low"],
                    "pivot_index":pivot_i,"break_index":i,"time":candle["time"]}
                protected_low = origin
                last_bos = None
                bias = "BULLISH"
                used_highs.add(pivot_i)
                continue

        elif bias == "BULLISH":
            # Solo perder el mínimo protegido invalida la estructura alcista.
            if protected_low and close < protected_low[1]:
                pivot_i, broken_level = protected_low
                origin = last_before(highs, pivot_i)
                last_choch = {"type":"CHoCH","direction":"BAJISTA",
                    "broken_level":broken_level,
                    "origin_index":origin[0] if origin else max(0,i-1),
                    "origin_price":origin[1] if origin else data[max(0,i-1)]["high"],
                    "pivot_index":pivot_i,"break_index":i,"time":candle["time"]}
                protected_high = origin
                last_bos = None
                bias = "BEARISH"
                used_lows.add(pivot_i)
                continue

            # Continuación alcista: actualizar el mínimo protegido con el
            # último swing low anterior al máximo que acaba de romperse.
            if active_high and active_high[0] not in used_highs and close > active_high[1]:
                pivot_i, broken_level = active_high
                origin = last_before(lows, pivot_i)
                if origin:
                    protected_low = origin
                last_bos = {"type":"BOS","direction":"ALCISTA",
                    "broken_level":broken_level,
                    "origin_index":origin[0] if origin else max(0,i-1),
                    "origin_price":origin[1] if origin else data[max(0,i-1)]["low"],
                    "pivot_index":pivot_i,"break_index":i,"time":candle["time"]}
                used_highs.add(pivot_i)

        # La transición bajista de vuelta a alcista también se valida por
        # ruptura del máximo protegido, no por un movimiento interno.
        elif bias == "BEARISH" and protected_high and close > protected_high[1]:
            pivot_i, broken_level = protected_high
            origin = last_before(lows, pivot_i)
            last_choch = {"type":"CHoCH","direction":"ALCISTA",
                "broken_level":broken_level,
                "origin_index":origin[0] if origin else max(0,i-1),
                "origin_price":origin[1] if origin else data[max(0,i-1)]["low"],
                "pivot_index":pivot_i,"break_index":i,"time":candle["time"]}
            protected_low = origin
            last_bos = None
            bias = "BULLISH"
            used_highs.add(pivot_i)

    latest_event = None
    for candidate in (last_bos, last_choch):
        if candidate and candidate["break_index"] == len(data) - 1:
            latest_event = candidate
    return {"bias":bias,"highs":highs,"lows":lows,
            "last_bos":last_bos,"last_choch":last_choch,"event":latest_event}

def structure_analysis_h1(data):
    """H1 con swings protegidos: los retrocesos internos no generan CHoCH.

    Un CHoCH bajista solo se confirma al cerrar por debajo del mínimo protegido
    que originó el último impulso alcista. Un CHoCH alcista requiere superar
    el máximo protegido del régimen bajista. El BOS visual asociado al CHoCH
    conserva el origen del impulso que produjo la ruptura estructural.
    """
    highs, lows = find_pivots(data)
    high_map = {i: p for i, p in highs}
    low_map = {i: p for i, p in lows}
    active_high = active_low = None
    used_highs, used_lows = set(), set()
    bias = "NEUTRAL"
    protected_low = protected_high = None
    last_bos = last_choch = None

    def last_pivot_before(pivots, index):
        return max((p for p in pivots if p[0] < index),
                   key=lambda p: p[0], default=None)

    for i, candle in enumerate(data):
        confirmed_index = i - PIVOT_RIGHT
        if confirmed_index in high_map:
            active_high = (confirmed_index, high_map[confirmed_index])
        if confirmed_index in low_map:
            active_low = (confirmed_index, low_map[confirmed_index])
        close = candle["close"]

        if bias == "NEUTRAL":
            broke_high = active_high and active_high[0] not in used_highs and close > active_high[1]
            broke_low = active_low and active_low[0] not in used_lows and close < active_low[1]
            if broke_high and not broke_low:
                pi, level = active_high
                origin = last_pivot_before(lows, pi)
                protected_low = origin
                last_bos = {"type":"BOS","direction":"ALCISTA","broken_level":level,
                    "origin_index":origin[0] if origin else max(0,i-1),
                    "origin_price":origin[1] if origin else data[max(0,i-1)]["low"],
                    "pivot_index":pi,"break_index":i,"time":candle["time"]}
                bias = "BULLISH"; used_highs.add(pi)
            elif broke_low and not broke_high:
                pi, level = active_low
                origin = last_pivot_before(highs, pi)
                protected_high = origin
                last_bos = {"type":"BOS","direction":"BAJISTA","broken_level":level,
                    "origin_index":origin[0] if origin else max(0,i-1),
                    "origin_price":origin[1] if origin else data[max(0,i-1)]["high"],
                    "pivot_index":pi,"break_index":i,"time":candle["time"]}
                bias = "BEARISH"; used_lows.add(pi)
            continue

        if bias == "BULLISH":
            # Solo la pérdida del mínimo protegido cambia el sesgo H1.
            if protected_low and close < protected_low[1]:
                pi, level = protected_low
                origin = last_pivot_before(highs, pi)
                last_choch = {"type":"CHoCH","direction":"BAJISTA","broken_level":level,
                    "origin_index":origin[0] if origin else max(0,i-1),
                    "origin_price":origin[1] if origin else data[max(0,i-1)]["high"],
                    "pivot_index":pi,"break_index":i,"time":candle["time"]}
                bias = "BEARISH"
                protected_high = origin
                last_bos = None
                used_lows.add(pi)
                continue

            # BOS alcista: nuevo máximo estructural; actualizar mínimo protegido
            # con el swing low que inició el tramo hacia ese máximo.
            if active_high and active_high[0] not in used_highs and close > active_high[1]:
                pi, level = active_high
                origin = last_pivot_before(lows, pi)
                if origin:
                    protected_low = origin
                last_bos = {"type":"BOS","direction":"ALCISTA","broken_level":level,
                    "origin_index":origin[0] if origin else max(0,i-1),
                    "origin_price":origin[1] if origin else data[max(0,i-1)]["low"],
                    "pivot_index":pi,"break_index":i,"time":candle["time"]}
                used_highs.add(pi)

        elif bias == "BEARISH":
            # Solo la superación del máximo protegido cambia el sesgo H1.
            if protected_high and close > protected_high[1]:
                pi, level = protected_high
                origin = last_pivot_before(lows, pi[0])
                last_choch = {"type":"CHoCH","direction":"ALCISTA","broken_level":level,
                    "origin_index":origin[0] if origin else max(0,i-1),
                    "origin_price":origin[1] if origin else data[max(0,i-1)]["low"],
                    "pivot_index":pi,"break_index":i,"time":candle["time"]}
                bias = "BULLISH"
                protected_low = origin
                last_bos = None
                used_highs.add(pi)
                continue

            if active_low and active_low[0] not in used_lows and close < active_low[1]:
                pi, level = active_low
                origin = last_pivot_before(highs, pi)
                if origin:
                    protected_high = origin
                last_bos = {"type":"BOS","direction":"BAJISTA","broken_level":level,
                    "origin_index":origin[0] if origin else max(0,i-1),
                    "origin_price":origin[1] if origin else data[max(0,i-1)]["high"],
                    "pivot_index":pi,"break_index":i,"time":candle["time"]}
                used_lows.add(pi)

    latest_event = None
    for candidate in (last_bos, last_choch):
        if candidate and candidate["break_index"] == len(data)-1:
            latest_event = candidate
    return {"bias":bias,"highs":highs,"lows":lows,
            "last_bos":last_bos,"last_choch":last_choch,"event":latest_event}

def analyze(tf, interval_ms):
    data = get_candles(tf, interval_ms)
    closes = [c["close"] for c in data]
    e20, e50 = ema(closes, EMA_FAST), ema(closes, EMA_SLOW)
    slope = ((e20[-1] / e20[-6]) - 1) * 100 if e20[-6] else 0
    adx_value = adx(data)
    # La dirección visible se determina por la última estructura confirmada,
    # no por EMA/ADX: la salida visible siempre es alcista o bajista.
    # H1 empareja el CHoCH de cambio de régimen con un BOS posterior.
    # M1, M5 y M15 conservan exactamente el comportamiento anterior.
    # H1 usa swings protegidos para no confundir retrocesos internos con cambio de tendencia.
    # M1/M5/M15 conservan la lógica existente sin modificaciones.
    structure = (structure_analysis_h1(data) if tf == "1h" else
        structure_analysis_m1(data) if tf == "1m" else
        structure_analysis(data))
    trend = {"BULLISH": "ALCISTA", "BEARISH": "BAJISTA"}.get(
        structure.get("bias")
    )
    return {"tf": tf, "data": data, "trend": trend, "ema20": e20, "ema50": e50,
            "structure": structure, "candle_time": data[-1]["time"]}



def has_structure_events(result):
    """Hay contenido estructural útil si existe al menos un BOS o CHoCH confirmado."""
    structure = result["structure"]
    return bool(structure.get("last_bos") or structure.get("last_choch"))


def structure_signature(result):
    """Identifica los últimos BOS y CHoCH, aunque no hayan ocurrido en la vela actual."""
    structure = result["structure"]
    parts = []
    for name in ("last_bos", "last_choch"):
        event = structure.get(name)
        if event:
            parts.append(
                f"{name}:{event['direction']}:{event['time']}:"
                f"{event['origin_price']:.8f}:{event['broken_level']:.8f}"
            )
    return "|".join(parts) or None

def nearest_target(result):
    data = result["data"]
    price = data[-1]["close"]
    if result.get("test_target"):
        target, label = result["test_target"]
        return target, "PRÓXIMA RESISTENCIA" if result["trend"] == "ALCISTA" else "PRÓXIMO SOPORTE"
    highs, lows = result["structure"]["highs"], result["structure"]["lows"]
    if result["trend"] == "ALCISTA":
        candidates = [p for _, p in highs if p > price]
        return (min(candidates), "PRÓXIMA RESISTENCIA") if candidates else (None, None)
    if result["trend"] == "BAJISTA":
        choch = result["structure"].get("last_choch")
        broken_pivot = choch.get("pivot_index") if choch and choch.get("direction") == "BAJISTA" else None
        if result.get("tf") == "1h":
            # No reutilizar como soporte el minimo que ya fue roto por el CHoCH.
            candidates = [
                p for i, p in lows
                if p < price and i != broken_pivot
                and (not choch or abs(p - choch["broken_level"]) > max(price * 0.0005, 10.0))
            ]
        else:
            candidates = [p for _, p in lows if p < price]
        return (max(candidates), "PRÓXIMO SOPORTE") if candidates else (None, None)
    return None, None


def draw_chart(tf, result, output_path=None, test_mode=False):
    data_all = result["data"]
    structure = result["structure"]
    chart_start = max(0, len(data_all) - CHART_CANDLES)
    events = [structure.get("last_bos"), structure.get("last_choch")]
    anchors = []
    for event in events:
        if event:
            anchors.extend([event.get("origin_index"), event.get("pivot_index")])
    anchors = [i for i in anchors if i is not None]
    if anchors:
        chart_start = min(chart_start, max(0, min(anchors) - 2))
    data = data_all[chart_start:]
    offset = chart_start
    lows = [v["low"] for v in data]
    highs = [v["high"] for v in data]
    price = data[-1]["close"]
    target, target_label = nearest_target(result)
    visible_levels = [min(lows), max(highs), price]
    if target is not None:
        visible_levels.append(float(target))
    for event in (structure.get("last_bos"), structure.get("last_choch")):
        if event:
            visible_levels.append(float(event.get("origin_price", event.get("broken_level"))))
            visible_levels.append(float(event.get("broken_level")))
    ymin, ymax = min(visible_levels), max(visible_levels)

    # Lienzo vertical 3:4 con identidad visual premium de Parfan BTC.
    fig = plt.figure(figsize=(9, 12), facecolor="#02070d")
    ax = fig.add_axes([0.055, 0.105, 0.79, 0.625])
    ax.set_facecolor("#020a0d")

    # Marco exterior azul eléctrico.
    frame = FancyBboxPatch((0.018, 0.075), 0.964, 0.68,
        boxstyle="round,pad=0.008,rounding_size=0.025",
        transform=fig.transFigure, fill=False, edgecolor="#19bfff",
        linewidth=2.0, zorder=20)
    fig.patches.append(frame)

    now = datetime.now(LOCAL_TZ)
    tf_label = {"1m": "1 MINUTO (M1)", "5m": "5 MINUTOS (M5)",
                "15m": "15 MINUTOS (M15)", "1h": "1 HORA (H1)"}[tf]
    fig.text(0.50, 0.955, "BTC/USDT", ha="center", va="center",
             color="#f3f7fb", fontsize=27, fontweight="bold")
    fig.text(0.965, 0.963, now.strftime("%d %b %Y"),
             ha="right", va="center", color="#f3f7fb", fontsize=11)
    fig.text(0.965, 0.932, now.strftime("%H:%M (UTC-3)"),
             ha="right", va="center", color="#dce8f2", fontsize=11)
    fig.text(0.50, 0.910, "ANÁLISIS DE ESTRUCTURA",
             ha="center", va="center", color="#eaf7ff",
             fontsize=15, fontweight="bold")
    fig.text(0.50, 0.815, tf_label, ha="center", va="center",
             color="#ffffff", fontsize=20, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.55", fc="#061522",
                       ec="#20bfff", lw=2.0))
    trend = result["trend"]
    if trend not in ("ALCISTA", "BAJISTA"):
        raise ValueError("No hay dirección estructural alcista/bajista confirmada para graficar")
    trend_color = "#20e66b" if trend == "ALCISTA" else "#ff4655"
    fig.text(0.075, 0.825, trend, ha="left", va="center",
             color=trend_color, fontsize=23, fontweight="bold",
             bbox=dict(boxstyle="round,pad=0.52", fc="#03120d" if trend == "ALCISTA" else "#1b080b",
                       ec=trend_color, lw=2.2))

    # Velas reales de BingX: verde alcista y rojo bajista.
    for i, candle in enumerate(data):
        color = "#00e65b" if candle["close"] >= candle["open"] else "#ff3d45"
        ax.vlines(i, candle["low"], candle["high"], color=color, linewidth=1.35, zorder=3)
        body_low = min(candle["open"], candle["close"])
        body_height = max(abs(candle["close"] - candle["open"]), price * 0.000012)
        ax.add_patch(Rectangle((i - 0.34, body_low), 0.68, body_height,
                               facecolor=color, edgecolor=color, linewidth=0.65, zorder=4))

    # CHoCH marca el nivel roto. BOS marca el origen del impulso que produjo
    # ese cambio: en alcista queda debajo (verde agua); en bajista, encima (rojo).
    choch = structure.get("last_choch")
    bos = structure.get("last_bos")
    plotted = []

    # Dibujar SIEMPRE los últimos BOS y CHoCH por separado, aunque la
    # tendencia EMA/ADX general esté lateral o ambos eventos tengan direcciones distintas.
    # En H1, el BOS mostrado es el origen del impulso asociado al CHoCH.
    # No se toma un BOS posterior independiente ni uno del régimen anterior.
    bos_to_draw = choch if tf in ("1m", "1h") and choch else bos
    if bos_to_draw:
        oi = bos_to_draw.get("origin_index")
        oy = float(bos_to_draw["origin_price"])
        if oi is not None and offset <= oi < len(data_all):
            direction = choch["direction"] if tf in ("1m", "1h") and choch else bos_to_draw["direction"]
            bullish = direction == "ALCISTA"
            plotted.append(("bos", f"BOS {direction}", oi-offset,
                            len(data) + 1.0, oy,
                            "#19e6df" if bullish else "#ff4655", direction))

    if choch:
        ci = choch.get("pivot_index", choch["break_index"])
        bi = choch["break_index"]
        cy = float(choch["broken_level"])
        if (ci is not None and bi is not None and
                offset <= ci < len(data_all) and offset <= bi < len(data_all)):
            bullish = choch["direction"] == "ALCISTA"
            plotted.append(("choch", f"CHoCH {choch['direction']}",
                            ci-offset, bi-offset, cy,
                            "#19e6df" if bullish else "#ff4655", choch["direction"]))

    # BOS se extiende hacia el eje de precios; CHoCH termina en la vela de ruptura.
    for key, label, x0, x1, level, color, direction in plotted:
        ax.plot([x0, x1], [level, level], color=color,
                linewidth=2.2, linestyle=(0, (5, 3)) if key == "choch" else "-",
                solid_capstyle="butt", zorder=7)
        ax.scatter([x0], [level], s=42, facecolors="#06111a",
                   edgecolors=color, linewidths=1.8, zorder=9)
        label_offset = 13 if key == "choch" else -15
        ax.annotate(label, (min(x0 + 2, len(data)-1), level),
                    xytext=(0, label_offset), textcoords="offset points",
                    color="white", fontsize=10, fontweight="bold",
                    ha="left", va="center", zorder=10,
                    bbox=dict(boxstyle="round,pad=0.28", fc="#06111a",
                              ec=color, lw=1.5))
        if key == "bos":
            ax.annotate(f"{level:,.2f}", (len(data)+1.0, level),
                        xytext=(5, 0), textcoords="offset points",
                        color="#ffffff", fontsize=10, fontweight="bold",
                        ha="left", va="center", clip_on=False,
                        bbox=dict(boxstyle="square,pad=0.28", fc=color, ec=color, lw=0.8),
                        zorder=12)

    # Próxima resistencia/soporte: solo pivotes reales confirmados, sin inventar zonas.
    if target is not None:
        ax.axhline(target, color="#f4f4f4", linewidth=1.5,
                   linestyle=(0, (6, 4)), alpha=0.95, zorder=5)
        ax.annotate(target_label, (len(data)*0.34, target),
                    xytext=(0, 13), textcoords="offset points",
                    color="#ffffff", fontsize=10, fontweight="bold",
                    ha="center", va="bottom",
                    bbox=dict(boxstyle="round,pad=0.25", fc="#071019",
                              ec="#f2f2f2", lw=1.0), zorder=8)
        ax.annotate(f"{target:,.2f}", (len(data)+1.0, target),
                    xytext=(5, 0), textcoords="offset points",
                    color="#ffffff", fontsize=10, fontweight="bold",
                    ha="left", va="center", clip_on=False,
                    bbox=dict(boxstyle="round,pad=0.28", fc="#111820",
                              ec="#f2f2f2", lw=1.0), zorder=12)

    # Precio actual destacado al borde derecho.
    current_color = "#00df62" if trend == "ALCISTA" else "#ff4655"
    ax.axhline(price, color=current_color, linewidth=0.8,
               linestyle=(0, (1, 3)), alpha=0.7, zorder=2)
    ax.annotate(f"{price:,.2f}", (len(data)+1.0, price),
                xytext=(5, 0), textcoords="offset points",
                color="#06110b", fontsize=11, fontweight="bold",
                ha="left", va="center", clip_on=False,
                bbox=dict(boxstyle="larrow,pad=0.3", fc=current_color,
                          ec=current_color, lw=0.8), zorder=13)

    # Ejes y grilla sobrios para mantener legibilidad.
    ax.set_xlim(-1, len(data) + 2.5)
    padding = max((ymax-ymin)*0.08, price*0.0008)
    ax.set_ylim(ymin-padding, ymax+padding)
    ax.yaxis.tick_right()
    ax.tick_params(axis="y", colors="#dce8f2", labelsize=10, length=0, pad=8)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda value, _pos: f"{value:,.2f}"))
    tick_count = min(6, len(data))
    tick_positions = sorted(set(round(i*(len(data)-1)/max(1,tick_count-1))
                                for i in range(tick_count)))
    ax.set_xticks(tick_positions)
    ax.set_xticklabels([datetime.fromtimestamp(data[i]["time"]/1000, LOCAL_TZ).strftime("%H:%M")
                        for i in tick_positions], color="#c5d4df", fontsize=9)
    ax.tick_params(axis="x", colors="#c5d4df", length=0, pad=8)
    ax.grid(True, color="#23404b", linewidth=0.65, alpha=0.55)
    for side in ("top", "left", "bottom"):
        ax.spines[side].set_visible(False)
    ax.spines["right"].set_color("#dce8f2")
    ax.spines["right"].set_linewidth(1.0)

    # Brillo inferior y pie informativo sutil.
    fig.text(0.50, 0.045, "PARFAN BTC  •  ANÁLISIS TÉCNICO",
             ha="center", va="center", color="#37caff", fontsize=10,
             fontweight="bold")
    fig.savefig(output_path or CHART_FILES[tf], dpi=180, facecolor=fig.get_facecolor(),
                format="png")
    plt.close(fig)


def send_current_market_test_images():
    """Envía gráficos de prueba con velas cerradas y actuales descargadas de BingX."""
    sent = 0
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    for tf, interval_ms in TIMEFRAMES.items():
        result = analyze(tf, interval_ms)
        candles = result["data"]
        if len(candles) < 100:
            raise RuntimeError(f"Datos insuficientes para {tf}: {len(candles)} velas")

        # Verifica que la última vela usada sea reciente y esté cerrada.
        last = candles[-1]
        age_ms = now_ms - (last["time"] + interval_ms)
        max_age_ms = interval_ms * 2
        if age_ms < -5_000 or age_ms > max_age_ms:
            raise RuntimeError(
                f"Datos desactualizados en {tf}: última vela cerrada hace "
                f"{max(0, age_ms) // 1000}s"
            )

        for candle in candles[-CHART_CANDLES:]:
            if not (candle["low"] <= min(candle["open"], candle["close"])
                    and candle["high"] >= max(candle["open"], candle["close"])
                    and candle["high"] >= candle["low"]):
                raise RuntimeError(f"OHLC inválido recibido de BingX en {tf}")

        # En prueba se muestran las cuatro temporalidades si hay al menos
        # un BOS o CHoCH confirmado, incluso con tendencia general lateral.
        if not has_structure_events(result) or result.get("trend") not in ("ALCISTA", "BAJISTA"):
            print(f"OMITIDA {tf}: sin dirección alcista/bajista confirmada por BOS/CHoCH.")
            continue

        # Prueba y ejecución normal usan exactamente el mismo archivo de salida.
        filename = CHART_FILES[tf]
        draw_chart(tf, result, output_path=filename, test_mode=True)
        candle_time = datetime.fromtimestamp(last["time"] / 1000, LOCAL_TZ)
        caption = (
            f"PRUEBA CON DATOS REALES — BTC/USDT — {tf.upper()}\n"
            f"TENDENCIA: {result['trend']}\n"
            f"Último BOS: {result['structure']['last_bos']['direction'] if result['structure'].get('last_bos') else 'Sin BOS'} | "
            f"Último CHoCH: {result['structure']['last_choch']['direction'] if result['structure'].get('last_choch') else 'Sin CHoCH'}\n"
            f"Última vela cerrada: {candle_time.strftime('%d/%m/%Y %H:%M:%S')} (UTC-3)\n"
            f"Fuente: BingX Perpetual | {len(candles)} velas OHLC reales. "
            "Se muestran los últimos eventos estructurales confirmados."
        )
        send_telegram_photo(CHART_FILES[tf], caption)
        print(
            f"PRUEBA REAL enviada: {tf} | archivo={CHART_FILES[tf]} | "
            f"tendencia={result['trend']} | "
            f"estructura={result['structure']['bias']} | "
            f"cierre={candle_time.isoformat()} | velas={len(candles)}"
        )
        sent += 1
        time.sleep(1.1)
    print(
        f"PRUEBA REAL COMPLETADA: {sent} imágenes enviadas de {len(TIMEFRAMES)} temporalidades revisadas. "
        "Solo se muestran direcciones ALCISTAS o BAJISTAS confirmadas por estructura."
    )

def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)


def event_key(event):
    if not event: return None
    return f"{event['type']}:{event['direction']}:{event['time']}:{event['origin_price']:.8f}"


def send_telegram_photo(path, caption):
    token, chat_id = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise RuntimeError("Faltan TELEGRAM_BOT_TOKEN o TELEGRAM_CHAT_ID en GitHub Secrets")
    boundary = "----ParfanBTCTrendBoundary"
    body = bytearray()
    for key, value in (("chat_id", chat_id), ("caption", caption)):
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n".encode())
    with open(path, "rb") as f: photo = f.read()
    body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{os.path.basename(path)}\"\r\n".encode())
    body.extend(b"Content-Type: image/png\r\n\r\n" + photo + b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendPhoto", data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST")
    with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not result.get("ok"):
        raise RuntimeError(f"Telegram rechazó {path}: {result}")


def caption_for(tf, result, event, trend_changed):
    trend = result["trend"]
    structure = result["structure"]
    bos = structure.get("last_bos")
    choch = structure.get("last_choch")
    if trend not in ("ALCISTA", "BAJISTA"):
        raise ValueError("No se envían gráficos sin dirección estructural confirmada")
    lines = [f"BTC/USDT — {tf.upper()} | TENDENCIA: {trend}"]
    lines.append(
        f"ÚLTIMO BOS: {bos['direction']} | Origen: {bos['origin_price']:,.2f}"
        if bos else "ÚLTIMO BOS: sin evento confirmado"
    )
    lines.append(
        f"ÚLTIMO CHoCH: {choch['direction']} | Nivel: {choch['broken_level']:,.2f}"
        if choch else "ÚLTIMO CHoCH: sin evento confirmado"
    )
    if trend_changed:
        lines.append("CAMBIO DE TENDENCIA GENERAL")
    lines.append("Análisis informativo. No ejecuta operaciones.")
    return "\n".join(lines)[:1024]


def main():
    # Ventana operativa Argentina (UTC-3): pausa total entre 02:00 y 08:00.
    local_now = datetime.now(LOCAL_TZ)
    if 2 <= local_now.hour < 8:
        print(f"FUERA DE HORARIO: {local_now.strftime('%H:%M')} (UTC-3). "
              "Parfan BTC Trend Analyzer permanece pausado entre 02:00 y 08:00.")
        return

    force_test = os.environ.get("FORCE_TELEGRAM_TEST", "").strip().lower() in ("1", "true", "yes", "on")
    if force_test:
        # Modo de validación: usa OHLC reales recientes de BingX.
        # No simula tendencias opuestas ni modifica el estado operativo.
        send_current_market_test_images()
        return

    previous = load_state()
    results, errors = {}, []
    for tf, interval_ms in TIMEFRAMES.items():
        try:
            results[tf] = analyze(tf, interval_ms)
        except Exception as exc:
            errors.append(f"{tf}: {exc}")
            print(f"ERROR {tf}: {exc}")
    if len(results) != len(TIMEFRAMES):
        raise RuntimeError("Analisis incompleto; no se envian imagenes ni se actualiza estado. " + "; ".join(errors))

    # No filtrar por tendencia general: si hay BOS o CHoCH confirmado,
    # enviar el gráfico incluso cuando EMA/ADX clasifique el mercado como lateral.
    eligible = {tf: result for tf, result in results.items()
                if has_structure_events(result) and result.get("trend") in ("ALCISTA", "BAJISTA")}
    updated = dict(previous)
    initial = not any(tf in previous for tf in TIMEFRAMES)
    trend_changes, event_changes = {}, {}
    for tf, result in results.items():
        old = previous.get(tf, {})
        key = structure_signature(result)
        updated[tf] = {"trend": result["trend"], "structure_key": key,
                       "candle_time": result["candle_time"]}

    if not eligible:
        print("Sin dirección alcista/bajista confirmada por BOS/CHoCH. No se generan ni envian imagenes.")
        save_state(updated)
        return

    for tf, result in eligible.items():
        old = previous.get(tf, {})
        trend_changes[tf] = initial or old.get("trend") != result["trend"]
        key = structure_signature(result)
        event_changes[tf] = bool(key and key != old.get("structure_key"))

    should_send = initial or any(trend_changes.values()) or any(event_changes.values())
    if should_send:
        for tf, result in eligible.items():
            draw_chart(tf, result)
        for tf, result in eligible.items():
            caption = caption_for(tf, result, None, trend_changes[tf])
            send_telegram_photo(CHART_FILES[tf], caption)
            print(f"Imagen {tf} enviada a Telegram")
    else:
        print("Sin cambios direccionales ni BOS/CHoCH nuevos. No se envian alertas.")

    save_state(updated)

if __name__ == "__main__":
    main()
