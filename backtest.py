
import csv
import io
import time
import zipfile
import urllib.request
import urllib.error

from datetime import datetime, timedelta, timezone

# CONFIGURACIÓN
BASE_URL = (
    "https://data.binance.vision/data/futures/um/daily/klines"
)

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
        headers={
            "User-Agent": "ParfanTradingEngine/1.0"
        }
    )

    try:
        with urllib.request.urlopen(
            request,
            timeout=60
        ) as response:
            zip_data = response.read()

    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise RuntimeError(
                f"No existe el archivo histórico de Binance "
                f"para {date_str}. "
                f"URL: {url}"
            )

        raise RuntimeError(
            f"Error HTTP {error.code} al descargar {date_str}"
        )

    candles = []

    with zipfile.ZipFile(
        io.BytesIO(zip_data)
    ) as archive:

        csv_name = archive.namelist()[0]

        with archive.open(csv_name) as file:

            reader = csv.reader(
                io.TextIOWrapper(
                    file,
                    encoding="utf-8"
                )
            )

            for row in reader:

                # Ignorar encabezados y filas inválidas.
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

    # Dejar tres días de margen para que Binance
    # publique los archivos históricos completos.
    end_date = today - timedelta(days=3)

    # Descargar exactamente 90 días calendario.
    start_date = end_date - timedelta(days=DAYS - 1)

    candles = {}

    current_date = start_date
    requests_count = 0

    print("PARFAN TRADING ENGINE")
    print("Fuente: Binance USD-M Futures")
    print("Contrato: BTCUSDT Perpetual")
    print("Temporalidad:", INTERVAL)
    print("Período:", DAYS, "días")
    print("Desde:", start_date)
    print("Hasta:", end_date)

    # DESCARGA DIARIA
    while current_date <= end_date:

        batch = download_day(current_date)

        requests_count += 1

        for candle in batch:
            candles[candle["time"]] = candle

        print(
            f"{current_date}: "
            f"{len(batch)} velas recibidas | "
            f"{len(candles)} acumuladas"
        )

        current_date += timedelta(days=1)

        time.sleep(0.15)

    # VERIFICAR HISTORIAL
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

    expected = range(
        start_ms,
        end_ms,
        CANDLE_MS
    )

    missing = [
        timestamp
        for timestamp in expected
        if timestamp not in candles
    ]

    if missing:

        examples = [
            datetime.fromtimestamp(
                timestamp / 1000,
                timezone.utc
            ).isoformat()
            for timestamp in missing[:10]
        ]

        raise RuntimeError(
            f"Historial incompleto: "
            f"faltan {len(missing)} velas. "
            f"Ejemplos: {examples}. "
            f"No se generó un CSV válido."
        )

    # ORDENAR VELAS
    ordered = [
        candles[timestamp]
        for timestamp in sorted(candles)
    ]

    # GENERAR CSV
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

        for candle in ordered:

            row = candle.copy()

            row["time"] = datetime.fromtimestamp(
                candle["time"] / 1000,
                timezone.utc
            ).isoformat()

            writer.writerow(row)

    # RESULTADO FINAL
    print("\nDESCARGA COMPLETADA")
    print("-------------------------")
    print("Velas guardadas:", len(ordered))
    print("Velas esperadas:", len(expected))
    print("Velas faltantes:", len(missing))
    print("Días descargados:", requests_count)
    print("Archivo:", OUTPUT_FILE)
    print("-------------------------")


if __name__ == "__main__":
    main()
    
