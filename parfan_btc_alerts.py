# -*- coding: utf-8 -*-
"""Alertas Bitcoin: hechos recientes y relevantes, enviados en tarjetas a Telegram."""

import json
import os
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from PIL import Image, ImageDraw, ImageFont

TOKEN = os.environ["BTC_TELEGRAM_TOKEN"]
CHAT_ID = os.environ["BTC_TELEGRAM_CHAT_ID"]
STATE_FILE = "btc_alerts_state.json"
IMAGE_FILE = "alerta_bitcoin.png"
MAX_AGE_HOURS = 36
MAX_PER_RUN = 8
MAX_TRANSLATION_ATTEMPTS = 3
ART = timezone(timedelta(hours=-3))

TOPICS = [
    ("FED Y TASAS", "Federal Reserve FOMC interest rates Powell",
     ["federal reserve", "fed ", "fomc", "interest rate", "jerome powell", "reserva federal", "tasas de interés"]),
    ("INFLACIÓN CPI", "US CPI inflation consumer price index",
     ["cpi", "consumer price index", "us inflation", "inflation rate", "inflación", "índice de precios"]),
    ("ETF BITCOIN", "Bitcoin spot ETF flows inflows outflows",
     ["bitcoin etf", "spot bitcoin etf", "btc etf", "etf de bitcoin"]),
    ("LIQUIDACIONES", "Bitcoin crypto market liquidation cascade",
     ["bitcoin liquidation", "btc liquidation", "crypto liquidation", "liquidaciones de bitcoin", "liquidación de bitcoin"]),
    ("DÓLAR DXY", "US dollar index DXY sharp move",
     ["dxy", "dollar index", "us dollar index", "índice dólar"]),
    ("BALLENAS", "Bitcoin whale large transaction exchange transfer",
     ["bitcoin whale", "btc whale", "whale transaction", "bitcoin transfer", "ballena bitcoin", "ballenas bitcoin"]),
    ("FUNDING Y OPEN INTEREST", "Bitcoin funding rate open interest futures",
     ["bitcoin funding", "btc funding", "funding rate", "bitcoin open interest", "btc open interest", "interés abierto"]),
    ("REGULACIÓN", "Bitcoin cryptocurrency regulation SEC legislation",
     ["bitcoin regulation", "crypto regulation", "sec bitcoin", "sec crypto", "bitcoin legislation", "regulación bitcoin", "regulación cripto"]),
    ("MINERÍA", "Bitcoin miners hashrate mining difficulty reserves",
     ["bitcoin miner", "bitcoin mining", "btc miner", "bitcoin hashrate", "mineros de bitcoin", "minería bitcoin"]),
    ("GEOPOLÍTICA Y NASDAQ", "geopolitical risk Nasdaq Bitcoin markets",
     ["bitcoin", "btc", "nasdaq", "geopolitical", "geopolítica"]),
]

# Solo verbos/expresiones de hechos reportados. No es una verificación periodística:
# es un filtro automático conservador que puede descartar noticias válidas.
CONFIRMED = [
    "raised", "raises", "hiked", "hikes", "cut rates", "cuts rates",
    "approved", "approves", "rejected", "rejects", "banned", "bans",
    "halted", "halts", "launched", "launches", "announced", "announces",
    "filed", "surged", "plunged", "crashed", "liquidated", "sold",
    "bought", "transferred", "recorded", "reached", "fell", "rose",
    "dropped", "reported", "confirmed", "signed", "passed", "blocked",
    "subió", "subieron", "aumentó", "recortó", "aprobó", "rechazó",
    "prohibió", "frenó", "lanzó", "anunció", "presentó", "registró",
    "alcanzó", "cayó", "desplomó", "vendió", "compró", "transfirió",
    "confirmó", "firmó", "bloqueó", "renunció"
]
SPECULATION = [
    "could", "might", "may ", "expected to", "forecast", "predict",
    "prediction", "considering", "plans to", "plan to", "proposes",
    "proposal", "would", "likely to", "potentially", "se espera",
    "podría", "podrian", "podrían", "prevé", "planea", "evalúa",
    "evalua", "estudia", "considera", "posible", "posibilidad",
    "pronóstico", "pronostico", "predicción", "prediccion"
]
EXCLUDE = [
    "price prediction", "technical analysis", "sponsored",
    "weekly roundup", "daily recap", "price target", "top 10"
]


def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 BitcoinAlerts/1.0"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return response.read()
        except Exception:
            if attempt == 2:
                raise
            time.sleep(5 * (attempt + 1))


def clean(value):
    value = unescape(value or "")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", value)).strip()


def parse_date(value):
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        return date.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def recent(date):
    if date is None:
        return False
    age = datetime.now(timezone.utc) - date
    return timedelta(0) <= age <= timedelta(hours=MAX_AGE_HOURS)


def format_date(date):
    return date.astimezone(ART).strftime("%d/%m/%Y - %H:%M ART")


def translate(text):
    last_error = None
    for attempt in range(MAX_TRANSLATION_ATTEMPTS):
        try:
            url = "https://translate.googleapis.com/translate_a/single?" + urllib.parse.urlencode({
                "client": "gtx", "sl": "auto", "tl": "es", "dt": "t", "q": text
            })
            data = json.loads(fetch(url, timeout=20).decode("utf-8"))
            result = "".join(p[0] for p in data[0] if p and p[0]).strip()
            if result and result.casefold() != text.strip().casefold():
                return result
            raise RuntimeError("Traducción vacía o sin cambios")
        except Exception as err:
            last_error = err
            if attempt + 1 < MAX_TRANSLATION_ATTEMPTS:
                time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Traducción fallida tras reintentos: {last_error}")


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("seen", []), list):
                return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"seen": []}


def font(size, bold=False):
    p = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    try:
        return ImageFont.truetype(p, size)
    except OSError:
        return ImageFont.load_default()


def wrap(draw, text, fnt, width):
    lines, current = [], ""
    for word in text.split():
        test = word if not current else current + " " + word
        if draw.textbbox((0, 0), test, font=fnt)[2] <= width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def impact(item):
    t = item["original_title"].lower()
    down = any(x in t for x in ["crash", "plunge", "outflow", "ban", "rejected", "hack", "bankruptcy", "war", "fell", "dropped", "cayó", "prohibió"])
    up = any(x in t for x in ["surge", "inflow", "approved", "rate cut", "rose", "subió", "aprobó"])
    if down and not up:
        return "POTENCIALMENTE BAJISTA", "El hecho podría generar presión sobre Bitcoin y los activos de riesgo.", (255, 91, 91)
    if up and not down:
        return "POTENCIALMENTE ALCISTA", "El hecho podría favorecer el interés por Bitcoin y los activos de riesgo.", (65, 220, 155)
    return "REQUIERE CONFIRMACIÓN", "La dirección del impacto no está clara. Hay que observar la reacción del mercado.", (255, 190, 75)


def create_image(item):
    # Formato vertical 9:16. La tarjeta de noticia crece según el titular:
    # nunca se limita el número de líneas ni se agregan puntos suspensivos.
    w, base_h = 1080, 1920
    white, blue, gold = (246, 249, 255), (0, 174, 255), (247, 184, 65)
    muted = (190, 202, 216)

    def wrap_complete(text, fnt, max_width):
        result = []
        for paragraph in str(text or "").splitlines() or [""]:
            words = paragraph.split()
            line = ""
            for word in words:
                candidate = word if not line else line + " " + word
                if d.textbbox((0, 0), candidate, font=fnt)[2] <= max_width:
                    line = candidate
                    continue
                if line:
                    result.append(line)
                    line = ""
                # También divide palabras excepcionalmente largas para evitar
                # que salgan del cuadro.
                piece = ""
                for char in word:
                    test = piece + char
                    if d.textbbox((0, 0), test, font=fnt)[2] <= max_width:
                        piece = test
                    else:
                        if piece:
                            result.append(piece)
                        piece = char
                line = piece
            if line:
                result.append(line)
        return result or [""]

    title_font = font(47, True)
    title_lines = wrap_complete(item["title"], title_font, 900)
    title_line_height = 66
    title_top = 535
    title_bottom = max(title_top + 650, title_top + len(title_lines) * title_line_height + 55)

    meta_y = title_bottom + 55
    impact_y = meta_y + 155
    impact_label, explanation, impact_color = impact(item)
    explanation_font = font(25)
    explanation_lines = wrap_complete(explanation, explanation_font, 900)
    impact_height = max(285, 170 + len(explanation_lines) * 38)
    footer_y = impact_y + impact_height + 190
    h = max(base_h, footer_y + 120)

    im = Image.new("RGB", (w, h), (3, 8, 16))
    d = ImageDraw.Draw(im)
    for x in range(0, w, 60):
        d.line((x, 0, x, h), fill=(10, 28, 43))
    for y in range(0, h, 60):
        d.line((0, y, w, y), fill=(10, 28, 43))

    d.text((65, 48), "ALERTAS BITCOIN", font=font(64, True), fill=white)
    d.text((70, 132), "INFORMACIÓN FINANCIERA", font=font(27, True), fill=blue)
    d.line((65, 205, 1015, 205), fill=blue, width=6)

    d.rounded_rectangle((55, 250, 1025, 350), radius=22,
                        fill=(5, 37, 61), outline=blue, width=4)
    d.text((90, 280), item["category"], font=font(34, True), fill=white)
    d.text((70, 425), "HECHO REPORTADO", font=font(27, True), fill=gold)

    # El recuadro se adapta a todo el texto del titular.
    d.rounded_rectangle((45, 475, 1035, title_bottom), radius=30,
                        outline=gold, width=4)
    text_y = title_top
    for line in title_lines:
        d.text((90, text_y), line, font=title_font, fill=white)
        text_y += title_line_height

    d.line((70, meta_y, 1010, meta_y), fill=(58, 95, 125), width=2)
    d.text((75, meta_y + 25), "FUENTE", font=font(21, True), fill=blue)
    source_lines = wrap_complete(item["source"], font(25, True), 410)
    for i, line in enumerate(source_lines[:3]):
        d.text((75, meta_y + 62 + i * 32), line, font=font(25, True), fill=white)

    d.text((565, meta_y + 25), "PUBLICADO", font=font(21, True), fill=blue)
    date_lines = wrap_complete(item["date"], font(23, True), 420)
    for i, line in enumerate(date_lines[:2]):
        d.text((565, meta_y + 62 + i * 32), line, font=font(23, True), fill=white)

    d.rounded_rectangle((55, impact_y, 1025, impact_y + impact_height),
                        radius=30, fill=(4, 14, 25), outline=blue, width=4)
    d.rounded_rectangle((85, impact_y - 24, 760, impact_y + 48),
                        radius=14, fill=gold)
    d.text((115, impact_y - 9), "IMPACTO POTENCIAL",
           font=font(29, True), fill=(12, 17, 23))
    d.text((95, impact_y + 80), impact_label,
           font=font(31, True), fill=impact_color)
    ey = impact_y + 140
    for line in explanation_lines:
        d.text((95, ey), line, font=explanation_font, fill=muted)
        ey += 38

    # Pie de tarjeta fijo al final del lienzo, sin invadir el contenido.
    cx, cy = 230, h - 175
    d.ellipse((cx-105, cy-105, cx+105, cy+105),
              fill=(28, 20, 8), outline=gold, width=10)
    d.ellipse((cx-86, cy-86, cx+86, cy+86), outline=(255, 218, 130), width=3)
    d.text((cx-55, cy-82), "₿", font=font(155, True), fill=gold)
    d.text((475, cy-20), "BITCOIN", font=font(42, True), fill=white)
    d.text((475, cy+38), "NOTICIAS Y MERCADOS", font=font(21, True), fill=blue)

    im.save(IMAGE_FILE, "PNG", optimize=True)

def send_photo(item):
    create_image(item)
    url = f"https://api.telegram.org/bot{TOKEN}/sendPhoto"
    boundary = "----BitcoinAlertsBoundary"
    body = bytearray()
    for name, value in {"chat_id": str(CHAT_ID), "caption": "ALERTA BITCOIN"}.items():
        body.extend(f"--{boundary}\r\n".encode())
        body.extend((f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n').encode())
    with open(IMAGE_FILE, "rb") as f:
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(b'Content-Disposition: form-data; name="photo"; filename="alerta_bitcoin.png"\r\n')
        body.extend(b"Content-Type: image/png\r\n\r\n" + f.read() + b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(url, data=bytes(body), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=40) as response:
        result = json.loads(response.read().decode())
    if not result.get("ok"):
        raise RuntimeError("Telegram rechazó la imagen")


def main():
    state = load_state()
    seen = set(state.get("seen", []))
    found = []
    # Google News por tema + RSS directos. Los feeds globales se descargan
    # una sola vez por ejecución para evitar solicitudes redundantes y bloqueos.
    feed_cache = {}
    translation_cache = {}
    successful_feeds = set()
    for category, query, terms in TOPICS:
        google_url = "https://news.google.com/rss/search?" + urllib.parse.urlencode({
            "q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"
        })
        feed_urls = [
            google_url,
            "https://www.coindesk.com/arc/outboundfeeds/rss/",
            "https://cointelegraph.com/rss",
        ]
        for url in feed_urls:
            try:
                if url not in feed_cache:
                    feed_cache[url] = ET.fromstring(fetch(url))
                root = feed_cache[url]
                successful_feeds.add(url)
                for entry in root.findall("./channel/item")[:30]:
                    title = clean(entry.findtext("title"))
                    link = (entry.findtext("link") or "").strip()
                    desc = clean(entry.findtext("description"))
                    if not title or not link or link in seen:
                        continue
                    published = parse_date(entry.findtext("pubDate"))
                    if not recent(published):
                        continue
                    text = (title + " " + desc).casefold()
                    if any(x in text for x in EXCLUDE):
                        continue
                    if not any(term in text for term in terms):
                        continue
                    # Filtrado menos restrictivo: descarta rumores explícitos,
                    # pero no exige un verbo concreto de "hecho confirmado".
                    headline = title.casefold()
                    if any(x in headline for x in SPECULATION):
                        continue
                    if any(x in headline for x in EXCLUDE):
                        continue
                    source_node = entry.find("source")
                    source = clean(source_node.text) if source_node is not None and source_node.text else "Fuente no informada"
                    try:
                        cache_key = title.casefold()
                        if cache_key not in translation_cache:
                            translation_cache[cache_key] = translate(title)
                        translated = translation_cache[cache_key]
                    except Exception as err:
                        # No marcar como vista: podrá reintentarse en la próxima ejecución.
                        print(f"Traducción pendiente; se reintentará: {err}")
                        continue
                    found.append({
                        "key": link, "category": category, "title": translated,
                        "original_title": title, "source": source,
                        "date": format_date(published), "published": published
                    })
            except Exception as err:
                print(f"Error en fuente {url} / categoría {category}: {err}")

    unique, keys = [], set()
    for item in sorted(found, key=lambda x: x["published"], reverse=True):
        if item["key"] not in keys:
            unique.append(item)
            keys.add(item["key"])
    sent = 0
    for item in unique[:MAX_PER_RUN]:
        try:
            send_photo(item)
            seen.add(item["key"])
            sent += 1
            time.sleep(1)
        except Exception as err:
            print(f"Error al enviar a Telegram: {err}")
    state["seen"] = list(seen)[-3000:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    print(f"Revisión terminada. Noticias detectadas: {len(unique)}. Tarjetas enviadas: {sent}.")
    if sent == 0:
        print("Sin envíos: revisar si no hubo noticias que superaran los filtros o si fallaron las fuentes/traducciones.")


if __name__ == "__main__":
    main()
