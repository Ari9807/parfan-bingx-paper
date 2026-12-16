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
LIMIT = 1440
CANDLE_MS = 5 * 60 * 1000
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
        result = json.loads(response.read().decode("utf-8"))

    if result.get("code") != 0:
        raise RuntimeError(
            f"BingX devolvió un error: {result.get('code')} - "
            f"{result.get('msg')}"
        )

    return result.get("data", [])


def main():
    now = datetime.now(timezone.utc)
    end_time = int(now.timestamp() * 1000)
    start_time = int((now - timedelta(days=DAYS)).timestamp() * 1000)

    # Excluimos la vela que todavía se está formando.
    end_time = (end_time // CANDLE_MS) * CANDLE_MS - 1

    candles = {}
    cursor = start_time
    request_count = 0

    print(f"Descargando {SYMBOL}, intervalo {INTERVAL}")
    print(f"Desde: {datetime.fromtimestamp(start_time / 1000, timezone.utc)}")
    print(f"Hasta: {datetime.fromtimestamp(end_time / 1000, timezone.utc)}")

    while cursor <= end_time:
        batch_end = min(
            end_time,
            cursor + (LIMIT * CANDLE_MS) - 1
        )

        batch = get_klines(cursor, batch_end)
        request_count += 1

        for candle in batch:
            candle_time = int(candle["time"])
            candles[candle_time] = {
                "time": candle_time,
                "open": float(candle["open"]),
                "high": float(candle["high"]),
                "low": float(candle["low"]),
                "close": float(candle["close"]),
                "volume": float(candle["volume"]),
            }

        print(
            f"Consulta {request_count}: "
            f"{len(batch)} velas recibidas. "
            f"Total acumulado: {len(candles)}"
        )

        # Avanza al siguiente bloque de tiempo.
        cursor = batch_end + 1
        time.sleep(1.1)

        if not batch and cursor <= end_time:
            print("No se recibieron más velas. Se detiene la descarga.")
            break

    ordered = [candles[t] for t in sorted(candles)]

    if not ordered:
        raise RuntimeError("No se descargaron velas. Revisá la respuesta de BingX.")

    with open(OUTPUT_FILE, "w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=["time", "open", "high", "low", "close", "volume"]
        )
        writer.writeheader()

        for candle in ordered:
            row = candle.copy()
            row["time"] = datetime.fromtimestamp(
                candle["time"] / 1000,
                timezone.utc
            ).isoformat()
            writer.writerow(row)

    print("\nDESCARGA FINALIZADA")
    print(f"Velas guardadas: {len(ordered)}")
    print(f"Archivo generado: {OUTPUT_FILE}")
    print(f"Consultas realizadas: {request_count}")


if __name__ == "__main__":
    main()
                        
