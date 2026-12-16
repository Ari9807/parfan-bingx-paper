
import csv
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_URL = "https://open-api.bingx.com"
ENDPOINT = "/openApi/swap/v3/quote/klines"

SYMBOL = "BTC-USDT"
INTERVAL = "5m"
DAYS = 90

CANDLE_MS = 5 * 60 * 1000
CHUNK_SIZE = 500
OUTPUT_FILE = "btc_usdt_5m_90d.csv"


def get_klines(start_ms, end_ms):
    params = {
        "symbol": SYMBOL,
        "interval": INTERVAL,
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": CHUNK_SIZE,
    }

    url = BASE_URL + ENDPOINT + "?" + urllib.parse.urlencode(params)

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ParfanTradingEngine/1.0"}
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))

    if result.get("code") != 0:
        raise RuntimeError(
            f"Error BingX: {result.get('code')} - {result.get('msg')}"
        )

    return result.get("data", [])


def main():
    now = datetime.now(timezone.utc)
    end_ms = int(now.timestamp() * 1000)

    # Última vela de 5 minutos completamente cerrada.
    end_ms = (end_ms // CANDLE_MS) * CANDLE_MS - 1

    start_ms = int(
        (now - timedelta(days=DAYS)).timestamp() * 1000
    )

    # Alinear el inicio con una apertura de vela.
    start_ms = ((start_ms + CANDLE_MS - 1) // CANDLE_MS) * CANDLE_MS

    candles = {}
    cursor = start_ms
    requests_count = 0

    print("PARFAN TRADING ENGINE")
    print("Descargando historial de BTC-USDT")
    print("Temporalidad:", INTERVAL)
    print("Período:", DAYS, "días")

    while cursor <= end_ms:
        chunk_end = min(
            end_ms,
            cursor + CHUNK_SIZE * CANDLE_MS - 1
        )

        batch = get_klines(cursor, chunk_end)
        requests_count += 1

        for candle in batch:
            timestamp = int(candle["time"])

            if cursor <= timestamp <= chunk_end:
                candles[timestamp] = {
                    "time": timestamp,
                    "open": float(candle["open"]),
                    "high": float(candle["high"]),
                    "low": float(candle["low"]),
                    "close": float(candle["close"]),
                    "volume": float(candle["volume"]),
                }

        print(
            f"Consulta {requests_count}: "
            f"{len(batch)} recibidas | "
            f"{len(candles)} acumuladas"
        )

        cursor = chunk_end + 1
        time.sleep(1.1)

    ordered = [candles[t] for t in sorted(candles)]

    if not ordered:
        raise RuntimeError("BingX no devolvió velas.")

    # Comprobar que no haya intervalos faltantes.
    expected = list(range(start_ms, end_ms + 1, CANDLE_MS))
    missing = [t for t in expected if t not in candles]

    if missing:
        examples = [
            datetime.fromtimestamp(t / 1000, timezone.utc).isoformat()
            for t in missing[:10]
        ]

        raise RuntimeError(
            f"Historial incompleto: faltan {len(missing)} velas. "
            f"Ejemplos: {examples}. No se generó un CSV válido."
        )

    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as file:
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
    
