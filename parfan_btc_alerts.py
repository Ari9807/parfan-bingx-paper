# -*- coding: utf-8 -*-
"""PARFAN BTC ALERTS — monitor independiente de noticias sobre Bitcoin."""

import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime

TOKEN = os.environ["BTC_TELEGRAM_TOKEN"]
CHAT_ID = os.environ["BTC_TELEGRAM_CHAT_ID"]
STATE_FILE = "btc_alerts_state.json"

TOPICS = [
    ("FED y tasas", "Federal Reserve FOMC interest rates Powell"),
    ("Inflación CPI", "US CPI inflation consumer price index"),
    ("ETF Bitcoin", "Bitcoin spot ETF flows inflows outflows"),
    ("Liquidaciones", "Bitcoin crypto market liquidation cascade"),
    ("Dólar DXY", "US dollar index DXY sharp move"),
    ("Ballenas", "Bitcoin whale large transaction exchange transfer"),
    ("Funding y Open Interest", "Bitcoin funding rate open interest futures"),
    ("Regulación", "Bitcoin cryptocurrency regulation SEC legislation"),
    ("Minería", "Bitcoin miners hashrate mining difficulty reserves"),
    ("Geopolítica y Nasdaq", "geopolitical risk Nasdaq Bitcoin markets"),
]

KEYWORDS = [
    "emergency", "unexpected", "surprise", "record", "crash",
    "surge", "plunge", "halt", "ban", "approved", "approval",
    "rejected", "lawsuit", "hack", "exploit", "default", "war",
    "sanctions", "rate cut", "rate hike", "fomc", "cpi",
    "inflation", "liquidation", "billion", "outflow", "inflow",
    "whale", "regulation", "sec", "etf", "bankruptcy",
    "desplome", "liquidación", "liquidacion", "guerra",
    "sanción", "sancion", "inflación", "inflacion", "aprobado",
    "rechazado", "hackeo", "reserva",
]

EXCLUDE = [
    "price prediction", "technical analysis", "sponsored",
    "weekly roundup", "daily recap",
]


def fetch(url):
    request = urllib.request.Request(
        url, headers={"User-Agent": "ParfanBTCAlerts/1.0"}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read()


def send_telegram(message):
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": CHAT_ID,
        "text": message,
        "disable_web_page_preview": "true",
    }).encode()

    request = urllib.request.Request(url, data=data)
    with urllib.request.urlopen(request, timeout=20) as response:
        result = json.loads(response.read().decode())

    if not result.get("ok"):
        raise RuntimeError("Telegram rechazó el mensaje")


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as file:
            return json.load(file)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"seen": []}


def format_date(value):
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return date.strftime("%d/%m/%Y %H:%M UTC")
    except Exception:
        return "Fecha no informada"


def main():
    state = load_state()
    seen = set(state.get("seen", []))
    new_items = []

    for category, query in TOPICS:
        url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({
            "q": query,
            "hl": "en-US",
            "gl": "US",
            "ceid": "US:en",
        })

        try:
            root = ET.fromstring(fetch(url))

            for item in root.findall("./channel/item")[:12]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                description = item.findtext("description") or ""
                description = re.sub(r"<[^>]+>", " ", description)
                text = (title + " " + description).lower()

                if not title or not link or link in seen:
                    continue

                if any(word in text for word in EXCLUDE):
                    continue

                matches = [word for word in KEYWORDS if word in text]
                if not matches:
                    continue

                source_element = item.find("source")
                source = (
                    source_element.text
                    if source_element is not None
                    else "Google News"
                )

                new_items.append({
                    "key": link,
                    "category": category,
                    "title": title,
                    "link": link,
                    "source": source,
                    "date": format_date(item.findtext("pubDate")),
                    "matches": matches[:4],
                })

        except Exception as error:
            print(f"Error en categoría {category}: {error}")

    unique = []
    added = set()

    for item in new_items:
        if item["key"] not in added:
            unique.append(item)
            added.add(item["key"])

    # Límite para evitar una ráfaga de mensajes.
    unique = unique[:8]

    for item in unique:
        message = (
            "PARFAN BTC ALERTS\n\n"
            f"Categoría: {item['category']}\n"
            f"Noticia: {item['title']}\n\n"
            f"Fuente: {item['source']}\n"
            f"Publicado: {item['date']}\n"
            f"Indicadores detectados: {', '.join(item['matches'])}\n\n"
            "Impacto: requiere análisis. El titular por sí solo "
            "no confirma una dirección alcista o bajista.\n\n"
            f"Enlace original:\n{item['link']}"
        )

        send_telegram(message)
        seen.add(item["key"])
        time.sleep(1)

    state["seen"] = list(seen)[-3000:]

    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)

    print(f"Revisión terminada. Alertas enviadas: {len(unique)}")


if __name__ == "__main__":
    main()

