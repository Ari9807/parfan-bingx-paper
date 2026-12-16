
import csv
import io
import time
import zipfile
import urllib.request
from datetime import datetime, timedelta, timezone

BASE_URL = "https://data.binance.vision/data/futures/um/daily/klines"
SYMBOL = "BTCUSDT"
INTERVAL = "5m"
DAYS = 90

CANDLE_MS = 5 * 60 * 1000
OUTPUT_FILE = "btc_usdt_5m_90d.csv"


def download_day(day):
    date_str = day.strftime("%Y-%m-%d")
    filename = f"{SYMBOL}-{INTERVAL}-{date_str}.zip"

    url = (
        f"{BASE_URL}/{SYMBOL}/{INTERVAL}/{filename}"
    )

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ParfanTradingEngine/1.0"}
    )

    with urllib.request.urlopen(request, timeout=60) as response:
        zip_data = response.read()

    candles = []

    with zipfile.ZipFile(io.BytesIO(zip_data)) as archive:
        csv_name = archive.namelist()[0]

        with archive.open(csv_name) as file:
            reader = csv.reader(
                io.TextIOWrapper(file, encoding="utf-8")
            )

            for row in reader:
                if not row or not row[0].isdigit():
                    continue

                candles.append({
                    "time": int(row[0]),
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),
                })

    return candles


def main():
    today = datetime.now(timezone.utc).date()

    # Se utilizan 90 días completos, hasta ayer UTC.
    end_date = today - timedelta(days=1)
    start_date = today - timedelta(days=DAYS)

    candles = {}
    current_date = start_date
    requests_count = 0

    print("PARFAN TRADING ENGINE")
    print("Fuente: Binance USD-M Futures")
    print("Contrato: BTCUSDT Perpetual")
    print("Temporalidad:", INTERVAL)
    print("Desde:", start_date)
    print("Hasta:", end_date)

    while current_date <= end_date:
        batch = download_day(current_date)
        requests_count += 1

        for candle in batch:
            candles[candle["time"]] = candle

        print(
            f"{current_date}: {len(batch)} velas | "
            f"{len(candles)} acumuladas"
        )

        current_date += timedelta(days=1)
        time.sleep(0.15)

    start_ms = int(
        datetime.combine(
            start_date,
            datetime.min.time(),
            tzinfo=timezone.utc
        ).timestamp() * 1000
    )

    end_ms = int(
        datetime.combine(
            end_date + timedelta(days=1),
            datetime.min.time(),
            tzinfo=timezone.utc
        ).timestamp() * 1000
    )

    expected = range(start_ms, end_ms, CANDLE_MS)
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
            f"Ejemplos: {examples}"
        )

    ordered = [candles[t] for t in sorted(candles)]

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
    print("Velas esperadas:", len(ordered) + len(missing))
    print("Velas faltantes:", len(missing))
    print("Días descargados:", requests_count)
    print("Archivo:", OUTPUT_FILE)


if __name__ == "__main__":
    main()
    
