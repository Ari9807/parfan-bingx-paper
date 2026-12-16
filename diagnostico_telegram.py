import json
import os
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE = "https://open-api.bingx.com"

PAIRS = [
    "BTC-USDT",
    "ETH-USDT",
    "XRP-USDT",
    "SOL-USDT",
    "LINK-USDT",
    "ADA-USDT",
    "AVAX-USDT"
]

INTERVALS = {
    "1h": 3600000,
    "5m": 300000
}

last_request = 0


def request(url):
    global last_request

    wait = 2 - (time.monotonic() - last_request)
    if wait > 0:
        time.sleep(wait)

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ParfanDiagnostic/1.0"}
    )

    with urllib.request.urlopen(req, timeout=25) as response:
        data = json.loads(response.read().decode())

    last_request = time.monotonic()

    if data.get("code") != 0:
        raise RuntimeError(
            f"BingX {data.get('code')}: {data.get('msg')}"
        )

    return data["data"]


def check(pair, interval):

    query = urllib.parse.urlencode({
        "symbol": pair,
        "interval": interval,
        "limit": 40
    })

    rows = request(
        f"{BASE}/openApi/swap/v3/quote/klines?{query}"
    )

    now = int(
        datetime.now(timezone.utc).timestamp() * 1000
    )

    closes = []

    for row in rows:

        if isinstance(row, dict):
            ts = int(row.get("time", row.get("openTime", 0)))
            close = float(row["close"])
        else:
            ts = int(row[0])
            close = float(row[4])

        if ts + INTERVALS[interval] <= now:
            closes.append(close)

    if len(closes) < 16:
        raise RuntimeError(
            f"Velas insuficientes: {len(closes)}"
        )

    changes = [
        closes[i] - closes[i - 1]
        for i in range(1, len(closes))
    ]

    gains = [max(x, 0) for x in changes]
    losses = [max(-x, 0) for x in changes]

    ag = sum(gains[:14]) / 14
    al = sum(losses[:14]) / 14

    for i in range(14, len(gains)):
        ag = (ag * 13 + gains[i]) / 14
        al = (al * 13 + losses[i]) / 14

    if al == 0:
        rsi = 100 if ag > 0 else 50
    elif ag == 0:
        rsi = 0
    else:
        rsi = 100 - 100 / (1 + ag / al)

    return len(closes), rsi


def telegram(message):

    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat = os.environ["TELEGRAM_CHAT_ID"]

    url = (
        f"https://api.telegram.org/bot{token}/sendMessage"
    )

    data = urllib.parse.urlencode({
        "chat_id": chat,
        "text": message
    }).encode()

    req = urllib.request.Request(url, data=data)

    with urllib.request.urlopen(req, timeout=30) as response:
        result = json.loads(response.read().decode())

    if not result.get("ok"):
        raise RuntimeError("Telegram rechazó el mensaje")


def main():

    for name in (
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID"
    ):
        if not os.getenv(name):
            raise RuntimeError(f"Falta el secreto {name}")

    report = [
        "PARFAN | DIAGNÓSTICO DE 7 PARES",
        ""
    ]

    passed = 0

    for pair in PAIRS:

        try:
            n1, r1 = check(pair, "1h")
            n5, r5 = check(pair, "5m")

            report.append(
                f"OK {pair} | "
                f"RSI 1H: {r1:.1f} | "
                f"RSI 5M: {r5:.1f}"
            )

            passed += 1

        except Exception as e:

            report.append(
                f"ERROR {pair}: {str(e)[:180]}"
            )

    report += [
        "",
        f"RESULTADO: {passed}/7 pares consultados correctamente.",
        "Prueba de datos y Telegram.",
        "No ejecuta operaciones ni fuerza señales."
    ]

    telegram("\n".join(report))


if __name__ == "__main__":
    main()
          
