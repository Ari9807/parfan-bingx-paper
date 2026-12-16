
import csv
import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# PARFAN TRADING ENGINE
# DESCARGA HISTORICA BINGX FUTUROS USDT-M

BASE_URL = "https://open-api.bingx.com"
ENDPOINT = "/openApi/swap/v3/quote/klines"

SYMBOL = "BTC-USDT"
INTERVAL = "1m"
DAYS = 90
LIMIT = 1440

OUTPUT_DIR = "data"
OUTPUT_FILE = os.path.join(
    OUTPUT_DIR, "btc_usdt_1m_90d.csv"
)

MINUTE_MS = 60_000


def get_candles(start_ms, end_ms):
    params = {
        "symbol": SYMBOL,
        "interval": INTERVAL,
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": LIMIT
    }

    query = urllib.parse.urlencode(params)
    url = f"{BASE_URL}{ENDPOINT}?{query}"

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ParfanTradingEngine/1.0"}
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))

    if result.get("code") != 0:
        raise RuntimeError(
            f"BingX error {result.get('code')}: "
            f"{result.get('msg')}"
        )

    data = result.get("data", [])

    candles = []

    for row in data:
        # Formato documentado: objetos OHLCV
        if isinstance(row, dict):
            candle = {
                "time": int(row["time"]),
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row["volume"])
            }

        # Compatibilidad con respuestas en formato array
        else:
            candle = {
                "time": int(row[0]),
                "open": float(row[1]),
                "high": float(row[2]),
                "low": float(row[3]),
                "close": float(row[4]),
                "volume": float(row[5])
            }

        candles.append(candle)

    return candles


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    now = datetime.now(timezone.utc)

    # Trabajar con minutos completos.
    end_ms = int(now.timestamp() * 1000)
    end_ms = (end_ms // MINUTE_MS) * MINUTE_MS

    start_ms = end_ms - DAYS * 24 * 60 * MINUTE_MS

    all_candles = {}
    cursor = start_ms

    total_requests = 0

    print("PARFAN TRADING ENGINE")
    print("Descarga histórica BingX Futuros")
    print(f"Par: {SYMBOL}")
    print(f"Temporalidad: {INTERVAL}")
    print(f"Período: {DAYS} días")
    print("Iniciando descarga...")

    while cursor < end_ms:
        chunk_end = min(
            cursor + LIMIT * MINUTE_MS,
            end_ms
        )

        candles = get_candles(
            cursor,
            chunk_end - 1
        )

        for candle in candles:
            candle_time = candle["time"]

            # Guardar solo velas del período solicitado
            # y excluir la vela que todavía se forma.
            if (
                start_ms <= candle_time < end_ms
                and candle_time + MINUTE_MS <= end_ms
            ):
                all_candles[candle_time] = candle

        total_requests += 1

        print(
            f"Solicitud {total_requests}: "
            f"{len(candles)} velas recibidas | "
            f"Total único: {len(all_candles)}"
        )

        cursor = chunk_end

        if cursor < end_ms:
            time.sleep(1.2)

    ordered = sorted(
        all_candles.values(),
        key=lambda x: x["time"]
    )

    with open(
        OUTPUT_FILE,
        "w",
        newline="",
        encoding="utf-8"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=[
                "time",
                "open",
                "high",
                "low",
                "close",
                "volume"
            ]
        )

        writer.writeheader()
        writer.writerows(ordered)

    expected = DAYS * 24 * 60
    received = len(ordered)
    missing = expected - received

    print("\nDESCARGA FINALIZADA")
    print(f"Velas esperadas: {expected}")
    print(f"Velas recibidas: {received}")
    print(f"Velas faltantes: {max(0, missing)}")
    print(f"Solicitudes: {total_requests}")
    print(f"Archivo: {OUTPUT_FILE}")

    if missing == 0:
        print("VALIDACION: COMPLETA")
    else:
        print("ADVERTENCIA: HAY INTERVALOS SIN DATOS")


if __name__ == "__main__":
    main()
      
