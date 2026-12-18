
# -*- coding: utf-8 -*-
"""Alertas Bitcoin: noticias en español con tarjetas visuales 3:4."""

import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import timezone, timedelta
from email.utils import parsedate_to_datetime
from PIL import Image, ImageDraw, ImageFont

TOKEN = os.environ["BTC_TELEGRAM_TOKEN"]
CHAT_ID = os.environ["BTC_TELEGRAM_CHAT_ID"]

STATE_FILE = "btc_alerts_state.json"
IMAGE_FILE = "alerta_bitcoin.png"

TOPICS = [
    ("FED Y TASAS", "Federal Reserve FOMC interest rates Powell"),
    ("INFLACIÓN CPI", "US CPI inflation consumer price index"),
    ("ETF BITCOIN", "Bitcoin spot ETF flows inflows outflows"),
    ("LIQUIDACIONES", "Bitcoin crypto market liquidation cascade"),
    ("DÓLAR DXY", "US dollar index DXY sharp move"),
    ("BALLENAS", "Bitcoin whale large transaction exchange transfer"),
    ("FUNDING Y OPEN INTEREST", "Bitcoin funding rate open interest futures"),
    ("REGULACIÓN", "Bitcoin cryptocurrency regulation SEC legislation"),
    ("MINERÍA", "Bitcoin miners hashrate mining difficulty reserves"),
    ("GEOPOLÍTICA Y NASDAQ", "geopolitical risk Nasdaq Bitcoin markets"),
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
    "could", "might", "expected to", "forecast",
    "predict", "considering", "plans to", "plan to",
    "proposes", "proposal", "would",
    "se espera", "podría", "podrian", "prevé", "preve",
    "planea", "planean", "evalúa", "evalua",
    "estudia", "considera", "posible", "posibilidad",
]


def fetch(url):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0"}
    )

    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                return response.read()
        except Exception:
            if attempt == 2:
                raise
            time.sleep(10 * (attempt + 1))

def translate_to_spanish(text):
    """Traduce el titular al español. Si falla, no envía el titular en inglés."""
    time.sleep(3)
    url = "https://translate.googleapis.com/translate_a/single?" + urllib.parse.urlencode({
        "client": "gtx",
        "sl": "auto",
        "tl": "es",
        "dt": "t",
        "q": text,
       })

    data = json.loads(fetch(url).decode("utf-8"))
    translated = "".join(
        part[0] for part in data[0] if part and part[0]
    )

    if not translated.strip():
        raise RuntimeError("La traducción llegó vacía")

    return translated.strip()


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

        argentina = date.astimezone(timezone(timedelta(hours=-3)))
        return argentina.strftime("%d/%m/%Y - %H:%M ART")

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
    text = (
        item["original_title"] + " " +
        " ".join(item["matches"])
    ).lower()

    bearish = [
        "crash", "plunge", "outflow", "ban", "rejected",
        "hack", "bankruptcy", "rate hike", "desplome",
        "war", "sanctions",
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
            "El acontecimiento podría generar presión sobre "
            "Bitcoin y los activos de riesgo.",
            (255, 91, 91),
        )

    if up and not down:
        return (
            "POTENCIALMENTE ALCISTA",
            "El acontecimiento podría favorecer el interés "
            "por Bitcoin y los activos de riesgo.",
            (65, 220, 155),
        )

    return (
        "REQUIERE CONFIRMACIÓN",
        "La dirección del impacto no está clara. Será necesario "
        "observar la reacción del precio y del mercado.",
        (255, 190, 75),
    )


def create_image(item):
    # Formato vertical 3:4.
    W, H = 900, 1200
    image = Image.new("RGB", (W, H), (3, 8, 16))
    draw = ImageDraw.Draw(image)

    white = (246, 249, 255)
    blue = (0, 174, 255)
    gold = (247, 184, 65)
    muted = (190, 202, 216)

    # Fondo tecnológico.
    for x in range(0, W, 60):
        draw.line((x, 0, x, H), fill=(10, 28, 43), width=1)

    for y in range(0, H, 60):
        draw.line((0, y, W, y), fill=(10, 28, 43), width=1)

    # Velas japonesas decorativas.
    candles = [
        (690, 820, 900, 0),
        (730, 760, 850, 1),
        (770, 790, 890, 0),
        (810, 710, 840, 1),
        (850, 670, 810, 1),
        (890, 640, 780, 1),
    ]

    for x, top, bottom, bullish in candles:
        color = (0, 210, 165) if bullish else (245, 75, 85)
        draw.line(
            (x + 12, top - 25, x + 12, bottom + 25),
            fill=color,
            width=4
        )
        draw.rectangle(
            (x, top, x + 24, bottom),
            fill=color
        )

    # Encabezado.
    draw.text(
        (55, 38),
        "ALERTAS BITCOIN",
        font=get_font(57, True),
        fill=white
    )

    draw.text(
        (60, 112),
        "INFORMACIÓN FINANCIERA",
        font=get_font(24, True),
        fill=blue
    )

    draw.line((55, 170, 845, 170), fill=blue, width=5)
    draw.line((55, 180, 235, 180), fill=gold, width=2)

    # Categoría.
    draw.rounded_rectangle(
        (48, 205, 852, 285),
        radius=18,
        fill=(5, 37, 61),
        outline=blue,
        width=3
    )

    category_lines = wrap_text(
        draw,
        item["category"],
        get_font(30, True),
        720
    )

    draw.text(
        (78, 227),
        category_lines[0],
        font=get_font(30, True),
        fill=white
    )

    # Titular.
    draw.text(
        (58, 315),
        "ÚLTIMA HORA",
        font=get_font(23, True),
        fill=gold
    )

    title_font = get_font(39, True)
    title_lines = wrap_text(
        draw,
        item["title"],
        title_font,
        760
    )

    if len(title_lines) > 4:
        title_lines = title_lines[:4]
        title_lines[-1] = title_lines[-1].rstrip(" .") + "..."

    y = 365

    for line in title_lines:
        draw.text(
            (58, y),
            line,
            font=title_font,
            fill=white
        )
        y += 52

    panel_bottom = max(575, y + 25)

    draw.rounded_rectangle(
        (35, 345, 865, panel_bottom),
        radius=25,
        outline=gold,
        width=3
    )

    # Fuente y fecha.
    meta_y = max(620, panel_bottom + 25)

    draw.line(
        (55, meta_y, 845, meta_y),
        fill=(58, 95, 125),
        width=2
    )

    draw.text(
        (60, meta_y + 20),
        "FUENTE",
        font=get_font(18, True),
        fill=blue
    )

    source_lines = wrap_text(
        draw,
        item["source"],
        get_font(22, True),
        350
    )

    for i, line in enumerate(source_lines[:2]):
        draw.text(
            (60, meta_y + 52 + i * 27),
            line,
            font=get_font(22, True),
            fill=white
        )

    draw.text(
        (470, meta_y + 20),
        "PUBLICADO",
        font=get_font(18, True),
        fill=blue
    )

    date_lines = wrap_text(
        draw,
        item["date"],
        get_font(20, True),
        340
    )

    for i, line in enumerate(date_lines[:2]):
        draw.text(
            (470, meta_y + 52 + i * 27),
            line,
            font=get_font(20, True),
            fill=white
        )

    # Panel de impacto.
    impact, explanation, color = get_impact(item)
    box_y = min(meta_y + 135, 850)

    draw.rounded_rectangle(
        (48, box_y, 852, box_y + 220),
        radius=25,
        fill=(4, 14, 25),
        outline=blue,
        width=3
    )

    draw.rounded_rectangle(
        (70, box_y - 18, 650, box_y + 35),
        radius=12,
        fill=gold
    )

    draw.text(
        (92, box_y - 10),
        "IMPACTO POTENCIAL",
        font=get_font(25, True),
        fill=(12, 17, 23)
    )

    draw.text(
        (78, box_y + 55),
        impact,
        font=get_font(26, True),
        fill=color
    )

    explanation_lines = wrap_text(
        draw,
        explanation,
        get_font(21),
        710
    )

    ey = box_y + 105

    for line in explanation_lines[:3]:
        draw.text(
            (78, ey),
            line,
            font=get_font(21),
            fill=muted
        )
        ey += 30

    # Moneda Bitcoin dorada.
    coin_x, coin_y = 190, 1080

    draw.ellipse(
        (coin_x - 95, coin_y - 95, coin_x + 95, coin_y + 95),
        fill=(28, 20, 8),
        outline=gold,
        width=9
    )

    draw.ellipse(
        (coin_x - 78, coin_y - 78, coin_x + 78, coin_y + 78),
        outline=(255, 218, 130),
        width=3
    )

    draw.text(
        (coin_x - 48, coin_y - 78),
        "₿",
        font=get_font(142, True),
        fill=gold
    )

    draw.text(
        (390, 1095),
        "BITCOIN",
        font=get_font(34, True),
        fill=white
    )

    draw.text(
        (390, 1140),
        "NOTICIAS Y MERCADOS",
        font=get_font(17, True),
        fill=blue
    )

    image.save(
        IMAGE_FILE,
        format="PNG",
        optimize=True
    )


def send_telegram_photo(item):
    create_image(item)

    url = f"https://api.telegram.org/bot{TOKEN}/sendPhoto"
    boundary = "----BitcoinAlertsBoundary"

    body = bytearray()

    fields = {
        "chat_id": str(CHAT_ID),
        "caption": "ALERTA BITCOIN",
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
            b'filename="alerta_bitcoin.png"\r\n'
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
        }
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
            "hl": "es-419",
            "gl": "US",
            "ceid": "US:es-419",
        })

        try:
            root = ET.fromstring(fetch(url))

            for item in root.findall("./channel/item")[:12]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                description = item.findtext("description") or ""

                description = re.sub(
                    r"<[^>]+>",
                    " ",
                    description
                )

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
                confirmed_events = [
                    "raised rates", "raises rates", "cut rates",
                    "cuts rates", "approved", "approves",
                    "rejected", "rejects", "banned", "bans",
                    "halted", "halts", "launched", "launches",
                    "announced", "announces", "filed",
                    "surged", "plunged", "crashed",
                    "liquidated", "sold", "bought",
                    "transferred", "record high", "record low",
                    "subió", "subieron", "aprobada", "aprobó",
                    "rechazó", "anunció", "prohibió",
                    "cayó", "desplomó", "alcanzó",
                ]

                if not any(event in text for event in confirmed_events):
                    continue
                source_element = item.find("source")

                source = (
                    source_element.text
                    if source_element is not None
                    else "Fuente no informada"
                )

                                try:
                    translated_title = translate_to_spanish(title)
                except Exception as error:
                    print(f"No se pudo traducir el titular: {error}")
                    translated_title = title

                new_items.append({
                    "key": link,
                    "category": category,
                    "title": translated_title,
                    "original_title": title,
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
        json.dump(
            state,
            file,
            ensure_ascii=False,
            indent=2
        )

    print(
        f"Revisión terminada. Tarjetas enviadas: {len(unique)}"
    )


if __name__ == "__main__":
    main()
