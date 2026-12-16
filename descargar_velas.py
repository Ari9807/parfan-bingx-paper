import csv
import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError

# PARFAN TRADING ENGINE
# HISTORIAL BINGX FUTUROS USDT-M

BASE_URL = "https://open-api.bingx.com"
ENDPOINT = "/openApi/swap/v3/quote/klines"

SYMBOL = "BTC-USDT"
INTERVAL = "1m"

DAYS = 9
LIMIT = 1440

OUTPUT_DIR = "data"
OUTPUT_FILE = os.path.join(
    OUTPUT_DIR,
    "btc_usdt_1m_9d.csv"
)

MINUTE_MS = 60_000
REQUEST_PAUSE = 5
MAX_RETRIES = 6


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
        headers={
            "User-Agent": "ParfanTradingEngine/1.0"
        }
    )

    for attempt in range(MAX_RETRIES):

        try:

            with urllib.request.urlopen(
                request,
                timeout=40
            ) as response:

                result = json.loads(
                    response.read().decode("utf-8")
                )

            if result.get("code") != 0:

                raise RuntimeError(
                    f"BingX error {result.get('code')}: "
                    f"{result.get('msg')}"
                )

            candles = []

            for row in result.get("data", []):

                if isinstance(row, dict):

                    candle = {
                        "time": int(row["time"]),
                        "open": float(row["open"]),
                        "high": float(row["high"]),
                        "low": float(row["low"]),
                        "close": float(row["close"]),
                        "volume": float(row["volume"])
                    }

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

        except (
            HTTPError,
            URLError,
            TimeoutError,
            RuntimeError
        ) as error:

            if attempt == MAX_RETRIES - 1:
                raise

            wait = min(
                60 * (2 ** attempt),
                600
            )

            print(
                f"Error: {error}",
                flush=True
            )

            print(
                f"Reintentando en {wait} segundos...",
                flush=True
            )

            time.sleep(wait)

    raise RuntimeError("No se pudo completar la descarga.")


def save_csv(candles):

    ordered = sorted(
        candles.values(),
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


def main():

    os.makedirs(
        OUTPUT_DIR,
        exist_ok=True
    )

    now_ms = int(
        datetime.now(timezone.utc).timestamp() * 1000
    )

    end_ms = (
        now_ms // MINUTE_MS
    ) * MINUTE_MS

    start_ms = (
        end_ms - DAYS * 24 * 60 * MINUTE_MS
    )

    all_candles = {}

    cursor = start_ms

    total_requests = 0

    print("PARFAN TRADING ENGINE", flush=True)
    print("BINGX FUTUROS USDT-M", flush=True)
    print(f"PAR: {SYMBOL}", flush=True)
    print(f"INTERVALO: {INTERVAL}", flush=True)
    print(f"DIAS: {DAYS}", flush=True)
    print("OBJETIVO: 12960 VELAS", flush=True)
    print("--------------------------------", flush=True)

    while cursor < end_ms:

        chunk_end = min(
            cursor + LIMIT * MINUTE_MS,
            end_ms
        )

        candles = get_candles(
            cursor,
            chunk_end - 1
        )

        total_requests += 1

        for candle in candles:

            candle_time = candle["time"]

            if (
                start_ms <= candle_time < end_ms
                and candle_time + MINUTE_MS <= end_ms
            ):

                all_candles[candle_time] = candle

        cursor = chunk_end

        save_csv(all_candles)

        print(
            f"Solicitud {total_requests} | "
            f"Recibidas: {len(candles)} | "
            f"Total: {len(all_candles)}",
            flush=True
        )

        if cursor < end_ms:
            time.sleep(REQUEST_PAUSE)

    ordered = sorted(
        all_candles.values(),
        key=lambda x: x["time"]
    )

    expected = DAYS * 24 * 60
    received = len(ordered)

    timestamps = [
        candle["time"]
        for candle in ordered
    ]

    missing_intervals = sum(
        1
        for i in range(1, len(timestamps))
        if timestamps[i] - timestamps[i - 1] != MINUTE_MS
    )

    print("--------------------------------", flush=True)
    print("DESCARGA FINALIZADA", flush=True)
    print(f"Esperadas: {expected}", flush=True)
    print(f"Recibidas: {received}", flush=True)
    print(f"Intervalos faltantes: {missing_intervals}", flush=True)
    print(f"Solicitudes: {total_requests}", flush=True)
    print(f"Archivo: {OUTPUT_FILE}", flush=True)

    if received == expected and missing_intervals == 0:
        print("VALIDACION: COMPLETA", flush=True)
    else:
        print("VALIDACION: INCOMPLETA", flush=True)


if __name__ == "__main__":
    main()
    
