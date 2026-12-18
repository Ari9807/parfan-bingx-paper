# -*- coding: utf-8 -*-
"""PARFAN BTC ALERTS - tarjetas de noticias 3:4 para Telegram."""

import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import timezone
from email.utils import parsedate_to_datetime
from PIL import Image, ImageDraw, ImageFont

TOKEN = os.environ["BTC_TELEGRAM_TOKEN"]
CHAT_ID = os.environ["BTC_TELEGRAM_CHAT_ID"]
STATE_FILE = "btc_alerts_state.json"
IMAGE_FILE = "btc_alert.png"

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
    "sanción", "sancion", "inflación", "inflacion",
    "aprobado", "rechazado", "hackeo", "reserva",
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


def get_font(size, bold=False):
    path = (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
        if bold else
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    )
    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default()


def wrap_text(draw, text, font, max_width):
    words = text.split()
    lines = []
    current = ""

    for word in words:
        candidate = word if not current else current + " " + word
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word

    if current:
        lines.append(current)

    return lines


def get_impact(item):
    text = (item["title"] + " " + " ".join(item["matches"])).lower()

    bearish = [
        "crash", "plunge", "outflow", "ban", "rejected",
        "hack", "bankruptcy", "rate hike", "desplome",
    ]
    bullish = [
        "surge", "inflow", "approved", "approval",
        "rate cut", "adoption", "aprobado",
    ]

    down = any(word in text for word in bearish)
    up = any(word in text for word in bullish)

    if down and not up:
        return (
            "POTENCIALMENTE BAJISTA",
            "Podría generar presión sobre BTC. Hay que confirmar "
            "la reacción del precio y el volumen.",
            (255, 95, 95),
        )

    if up and not down:
        return (
            "POTENCIALMENTE ALCISTA",
            "Podría favorecer a BTC. Hay que confirmar "
            "la reacción del precio y el volumen.",
            (70, 220, 155),
        )

    return (
        "REQUIERE CONFIRMACIÓN",
        "El titular no define por sí solo la dirección de BTC. "
        "Es necesario verificar la reacción del mercado.",
        (255, 190, 75),
    )


def create_image(item):
    W, H = 900, 1200
    image = Image.new("RGB", (W, H), (5, 13, 25))
    draw = ImageDraw.Draw(image)

    white = (245, 248, 252)
    blue = (0, 174, 255)
    gold = (245, 184, 72)
    muted = (170, 190, 208)

    # Fondo técnico
    for x in range(0, W, 70):
        draw.line((x, 0, x, H), fill=(13, 32, 49), width=1)
    for y in range(0, H, 70):
        draw.line((0, y, W, y), fill=(13, 32, 49), width=1)

    # Encabezado
    draw.text((58, 42), "PARFAN", font=get_font(76, True), fill=white)
    draw.text((62, 130), "B T C   A L E R T S",
              font=get_font(29, True), fill=blue)
    draw.line((60, 185, 840, 185), fill=blue, width=5)

    # Categoría
    draw.rounded_rectangle(
        (55, 220, 845, 300), radius=18,
        fill=(8, 38, 61), outline=blue, width=3
    )
    category_lines = wrap_text(
        draw, item["category"].upper(), get_font(31, True), 720
    )
    draw.text((80, 241), category_lines[0], font=get_font(31, True),
              fill=white)

    # Titular
    draw.text((62, 345), "ALERTA DE MERCADO",
              font=get_font(23, True), fill=gold)

    title_font = get_font(42, True)
    lines = wrap_text(draw, item["title"], title_font, 770)
    lines = lines[:5]

    if len(wrap_text(draw, item["title"], title_font, 770)) > 5:
        lines[-1] = lines[-1].rstrip(" .") + "..."

    y = 395
    for line in lines:
        draw.text((62, y), line, font=title_font, fill=white)
        y += 55

    # Fuente y fecha
    meta_y = max(690, y + 25)
    draw.line((60, meta_y, 840, meta_y),
              fill=(55, 91, 116), width=2)

    draw.text((62, meta_y + 25), "FUENTE",
              font=get_font(19, True), fill=blue)
    source_lines = wrap_text(
        draw, item["source"], get_font(23, True), 360
    )
    for i, line in enumerate(source_lines[:2]):
        draw.text((62, meta_y + 58 + i * 29), line,
                  font=get_font(23, True), fill=white)

    draw.text((480, meta_y + 25), "PUBLICADO",
              font=get_font(19, True), fill=blue)
    draw.text((480, meta_y + 60), item["date"],
              font=get_font(21, True), fill=white)

    # Impacto potencial
    impact, explanation, color = get_impact(item)
    box_y = meta_y + 145

    draw.rounded_rectangle(
        (55, box_y, 845, box_y + 230),
        radius=24, fill=(8, 20, 32), outline=color, width=3
    )

    draw.text((85, box_y + 24), "IMPACTO POTENCIAL",
              font=get_font(22, True), fill=color)
    draw.text((85, box_y + 67), impact,
              font=get_font(29, True), fill=white)

    explanation_lines = wrap_text(
        draw, explanation, get_font(22), 700
    )
    ey = box_y + 120
    for line in explanation_lines[:3]:
        draw.text((85, ey), line, font=get_font(22), fill=muted)
        ey += 32

    draw.text(
        (60, 1145),
        "Información de mercado | No es una señal de trading",
        font=get_font(16), fill=(130, 153, 172)
    )

    image.save(IMAGE_FILE, format="PNG", optimize=True)


def send_telegram_photo(item):
    create_image(item)

    url = f"https://api.telegram.org/bot{TOKEN}/sendPhoto"
    boundary = "----ParfanBTCAlertBoundary"

    body = bytearray()

    fields = {
        "chat_id": str(CHAT_ID),
        "caption": "PARFAN BTC ALERTS",
    }

    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
            f"{value}\r\n".encode()
        )

    with open(IMAGE_FILE, "rb") as file:
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(
            b'Content-Disposition: form-data; name="photo"; '
            b'filename="parfan_btc_alert.png"\r\n'
        )
        body.extend(b"Content-Type: image/png\r\n\r\n")
        body.extend(file.read())
        body.extend(b"\r\n")

    body.extend(f"--{boundary}--\r\n".encode())

    request = urllib.request.Request(
        url,
        data=bytes(body),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}"
        },
    )

    with urllib.request.urlopen(request, timeout=40) as response:
        result = json.loads(response.read().decode())

    if not result.get("ok"):
        raise RuntimeError("Telegram rechazó la imagen")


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

                matches = [
                    word for word in KEYWORDS if word in text
                ]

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

    unique = unique[:8]

    for item in unique:
        send_telegram_photo(item)
        seen.add(item["key"])
        time.sleep(1)

    state["seen"] = list(seen)[-3000:]

    with open(STATE_FILE, "w", encoding="utf-8") as file:
        json.dump(state, file, ensure_ascii=False, indent=2)

    print(f"Revisión terminada. Imágenes enviadas: {len(unique)}")


if __name__ == "__main__":
    main()
