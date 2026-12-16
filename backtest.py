
import csv
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_URL = "https://fapi.binance.com"
ENDPOINT = "/fapi/v1/klines"

SYMBOL = "BTCUSDT"
INTERVAL = "5m"
DAYS = 90

CANDLE_MS = 5 * 60 * 1000
LIMIT = 1000
OUTPUT_FILE = "btc_usdt_5m_90d.csv"


def get_klines(start_ms, end_ms):
    params = {
        "symbol": SYMBOL,
        "interval": INTERVAL,
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": LIMIT,
    }

    url = BASE_URL + ENDPOINT + "?" + urllib.parse.urlencode(params)

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ParfanTradingEngine/1.0"}
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        data = json.loads(response.read().decode("utf-8"))

    if not isinstance(data, list):
        raise RuntimeError(f"Respuesta inesperada de Binance: {data}")

    return data


def main():
    now = datetime.now(timezone.utc)

    end_ms = int(now.timestamp() * 1000)
    end_ms = (end_ms // CANDLE_MS) * CANDLE_MS - 1

    start_ms = int(
        (now - timedelta(days=DAYS)).timestamp() * 1000
    )
    start_ms = (
        (start_ms + CANDLE_MS - 1) // CANDLE_MS
    ) * CANDLE_MS

    candles = {}
    cursor = start_ms
    requests_count = 0

    print("PARFAN TRADING ENGINE")
    print("Fuente: Binance USD-M Futures")
    print("Contrato: BTCUSDT Perpetual")
    print("Temporalidad:", INTERVAL)
    print("Período:", DAYS, "días")

    while cursor <= end_ms:
        chunk_end = min(
            end_ms,
            cursor + LIMIT * CANDLE_MS - 1
        )

        batch = get_klines(cursor, chunk_end)
        requests_count += 1

        for candle in batch:
            timestamp = int(candle[0])

            if cursor <= timestamp <= chunk_end:
                candles[timestamp] = {
                    "time": timestamp,
                    "open": float(candle[1]),
                    "high": float(candle[2]),
                    "low": float(candle[3]),
                    "close": float(candle[4]),
                    "volume": float(candle[5]),
                }

        print(
            f"Consulta {requests_count}: "
            f"{len(batch)} recibidas | "
            f"{len(candles)} acumuladas"
        )

        cursor = chunk_end + 1
        time.sleep(0.25)

    ordered = [candles[t] for t in sorted(candles)]

    if not ordered:
        raise RuntimeError("Binance no devolvió velas.")

    expected = list(range(start_ms, end_ms + 1, CANDLE_MS))
    missing = [t for t in expected if t not in candles]

    if missing:
        examples = [
            datetime.fromtimestamp(
                t / 1000, timezone.utc
            ).isoformat()
            for t in missing[:10]
        ]

        raise RuntimeError(
            f"Historial incompleto: faltan {len(missing)} velas. "
            f"Ejemplos: {examples}. No se generó un CSV válido."
        )

    with open(
        OUTPUT_FILE, "w", newline="", encoding="utf-8"
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=[
                "time", "open", "high",
                "low", "close", "volume"
            ]
        )

        writer.writeheader()

        for candle in ordered:
            row = candle.copy()
            row["time"] = datetime.fromtimestamp(
                candle["time"] / 1000,
                timezone.utc
            ).isoformat()
            writer.writerow(row)

    print("\nDESCARGA COMPLETADA")
    print("Velas guardadas:", len(ordered))
    print("Velas esperadas:", len(expected))
    print("Velas faltantes:", len(missing))
    print("Consultas realizadas:", requests_count)
    print("Archivo:", OUTPUT_FILE)


if __name__ == "__main__":
    main()
    
