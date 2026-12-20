import json
import os
import sqlite3
import time
from datetime import datetime, timezone, timedelta

import requests

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
API = f"https://api.telegram.org/bot{TOKEN}"
DB_PATH = os.getenv("CHECKLIST_DB_PATH", "btc_checklist.sqlite3")
TZ_AR = timezone(timedelta(hours=-3))
FIELDS = [
    ("trend_1m", "Tendencia en 1 minuto", ["Alcista", "Bajista", "Lateral"]),
    ("trend_5m", "Tendencia en 5 minutos", ["Alcista", "Bajista", "Lateral"]),
    ("trend_15m", "Tendencia en 15 minutos", ["Alcista", "Bajista", "Lateral"]),
    ("rsi_1m", "RSI en 1 minuto", ["Sobrecompra", "Sobreventa", "Neutral"]),
    ("rsi_5m", "RSI en 5 minutos", ["Sobrecompra", "Sobreventa", "Neutral"]),
    ("rsi_15m", "RSI en 15 minutos", ["Sobrecompra", "Sobreventa", "Neutral"]),
    ("volume_1m", "Volumen en 1 minuto", ["Aumentando", "Disminuyendo", "Normal"]),
    ("volume_5m", "Volumen en 5 minutos", ["Aumentando", "Disminuyendo", "Normal"]),
    ("volume_15m", "Volumen en 15 minutos", ["Aumentando", "Disminuyendo", "Normal"]),
    ("direction", "¿Qué dirección querés evaluar?", ["LONG", "SHORT", "Sin definir"]),
]

def db():
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS sessions (
        chat_id INTEGER PRIMARY KEY, answers TEXT NOT NULL, step INTEGER NOT NULL,
        updated_at TEXT NOT NULL
    )""")
    return con

def api(method, **payload):
    response = requests.post(f"{API}/{method}", json=payload, timeout=40)
    response.raise_for_status()
    data = response.json()
    if not data.get("ok"):
        raise RuntimeError(data)
    return data["result"]

def keyboard(options, field):
    return {"inline_keyboard": [
        [{"text": option, "callback_data": f"{field}:{i}"}]
        for i, option in enumerate(options)
    ] + [[{"text": "Cancelar", "callback_data": "cancel"}]]}

def question(chat_id, message_id=None):
    con = db()
    row = con.execute("SELECT answers, step FROM sessions WHERE chat_id=?", (chat_id,)).fetchone()
    con.close()
    if not row:
        return
    answers, step = json.loads(row[0]), row[1]
    field, title, options = FIELDS[step]
    text = f"CHECKLIST BTC/USDT\n\n{step + 1}/{len(FIELDS)} · {title}"
    payload = {"chat_id": chat_id, "text": text, "reply_markup": keyboard(options, field)}
    if message_id:
        payload["message_id"] = message_id
        api("editMessageText", **payload)
    else:
        api("sendMessage", **payload)

def start(chat_id):
    con = db()
    con.execute("INSERT OR REPLACE INTO sessions VALUES (?, ?, ?, ?)",
                (chat_id, "{}", 0, datetime.now(TZ_AR).isoformat()))
    con.commit()
    con.close()
    api("sendMessage", chat_id=chat_id,
        text="Vamos a completar el análisis de BTC/USDT. Elegí la condición que ves en TradingView para cada temporalidad. Al final vas a recibir un resumen para copiar y enviarme.")
    question(chat_id)

def finish(chat_id, answers):
    labels = {
        "trend_1m": "Tendencia M1", "trend_5m": "Tendencia M5", "trend_15m": "Tendencia M15",
        "rsi_1m": "RSI M1", "rsi_5m": "RSI M5", "rsi_15m": "RSI M15",
        "volume_1m": "Volumen M1", "volume_5m": "Volumen M5", "volume_15m": "Volumen M15",
        "direction": "Dirección a evaluar"
    }
    lines = ["CHECKLIST BTC/USDT", f"Fecha: {datetime.now(TZ_AR).strftime('%d/%m/%Y %H:%M')} (Argentina)", ""]
    for key, _, _ in FIELDS:
        lines.append(f"{labels[key]}: {answers.get(key, 'Sin completar')}")
    lines += ["", "Evaluar escenarios LONG y SHORT; entrada, SL y TP según estructura del mercado."]
    summary = "\n".join(lines)
    api("sendMessage", chat_id=chat_id, text="Checklist completa. Copiá este resumen y pegalo en tu conversación con ChatGPT:\n\n" + summary)
    api("sendMessage", chat_id=chat_id, text="Para hacer otra evaluación, escribí /start.")

def handle_callback(callback):
    chat_id = callback["message"]["chat"]["id"]
    message_id = callback["message"]["message_id"]
    data = callback.get("data", "")
    api("answerCallbackQuery", callback_query_id=callback["id"])
    if data == "cancel":
        con = db()
        con.execute("DELETE FROM sessions WHERE chat_id=?", (chat_id,))
        con.commit()
        con.close()
        api("editMessageText", chat_id=chat_id, message_id=message_id, text="Checklist cancelada. Escribí /start cuando quieras comenzar otra.")
        return
    try:
        field, raw_index = data.split(":", 1)
        index = int(raw_index)
        step = next(i for i, item in enumerate(FIELDS) if item[0] == field)
        option = FIELDS[step][2][index]
    except (ValueError, StopIteration, IndexError):
        return
    con = db()
    row = con.execute("SELECT answers, step FROM sessions WHERE chat_id=?", (chat_id,)).fetchone()
    if not row or row[1] != step:
        con.close()
        return
    answers = json.loads(row[0])
    answers[field] = option
    next_step = step + 1
    if next_step >= len(FIELDS):
        con.execute("DELETE FROM sessions WHERE chat_id=?", (chat_id,))
    else:
        con.execute("UPDATE sessions SET answers=?, step=?, updated_at=? WHERE chat_id=?",
                    (json.dumps(answers, ensure_ascii=False), next_step,
                     datetime.now(TZ_AR).isoformat(), chat_id))
    con.commit()
    con.close()
    if next_step >= len(FIELDS):
        api("editMessageText", chat_id=chat_id, message_id=message_id, text="Última respuesta guardada.")
        finish(chat_id, answers)
    else:
        question(chat_id, message_id)

def main():
    offset = None
    print("BTC checklist bot iniciado", flush=True)
    while True:
        try:
            updates = api("getUpdates", offset=offset, timeout=30, allowed_updates=["message", "callback_query"])
            for update in updates:
                offset = update["update_id"] + 1
                if "callback_query" in update:
                    handle_callback(update["callback_query"])
                elif "message" in update:
                    message = update["message"]
                    chat_id = message["chat"]["id"]
                    command = message.get("text", "").strip().split()
                    if command and command[0].startswith("/start"):
                        start(chat_id)
                    elif command and command[0].startswith("/cancel"):
                        con = db()
                        con.execute("DELETE FROM sessions WHERE chat_id=?", (chat_id,))
                        con.commit()
                        con.close()
                        api("sendMessage", chat_id=chat_id, text="Checklist cancelada.")
                    else:
                        api("sendMessage", chat_id=chat_id, text="Escribí /start para comenzar la checklist.")
        except Exception as exc:
            print(f"Error: {exc}", flush=True)
            time.sleep(5)

if __name__ == "__main__":
    main()
