
import requests
import json
import os
import csv
from datetime import datetime, timezone

# PARFAN TRADING BOT
# SOLO SIMULACION - NO REALIZA OPERACIONES

URL = "https://open-api.bingx.com/openApi/spot/v2/market/kline"

SALDO_INICIAL = 100.0
RIESGO = 0.005
SIMBOLO = "BTC-USDT"
INTERVALO = "4h"

ARCHIVO_ESTADO = "estado_bot.json"
ARCHIVO_OPERACIONES = "operaciones.csv"


def cargar_estado():
    if os.path.exists(ARCHIVO_ESTADO):
        with open(ARCHIVO_ESTADO, "r") as f:
            return json.load(f)

    return {
        "saldo": SALDO_INICIAL,
        "posicion": None,
        "ultima_vela": None
    }


def guardar_estado(estado):
    with open(ARCHIVO_ESTADO, "w") as f:
        json.dump(estado, f, indent=4)


def obtener_velas():
    respuesta = requests.get(
        URL,
        params={
            "symbol": SIMBOLO,
            "interval": INTERVALO,
            "limit": 300
        },
        timeout=20
    )

    respuesta.raise_for_status()
    datos = respuesta.json()

    if datos.get("code") != 0:
        raise Exception("Error de BingX: " + str(datos))

    velas = datos.get("data", [])

    if not velas:
        raise Exception("BingX no devolvio velas")

    resultado = []

    for v in velas:
        if isinstance(v, dict):
            apertura = float(v["open"])
            maximo = float(v["high"])
            minimo = float(v["low"])
            cierre = float(v["close"])
            tiempo = int(v.get("closeTime", v.get("close_time", 0)))
        else:
            apertura = float(v[1])
            maximo = float(v[2])
            minimo = float(v[3])
            cierre = float(v[4])
            tiempo = int(v[6])

        if tiempo > 0 and tiempo < int(datetime.now().timestamp() * 1000):
            resultado.append({
                "open": apertura,
                "high": maximo,
                "low": minimo,
                "close": cierre,
                "time": tiempo
            })

    return resultado


def calcular_ema(valores, periodo):
    k = 2 / (periodo + 1)
    ema = valores[0]

    for precio in valores[1:]:
        ema = precio * k + ema * (1 - k)

    return ema


def registrar_operacion(datos):
    existe = os.path.exists(ARCHIVO_OPERACIONES)

    with open(ARCHIVO_OPERACIONES, "a", newline="") as f:
        campos = list(datos.keys())
        escritor = csv.DictWriter(f, fieldnames=campos)

        if not existe:
            escritor.writeheader()

        escritor.writerow(datos)


def ejecutar():
    estado = cargar_estado()
    velas = obtener_velas()

    if len(velas) < 205:
        print("No hay suficientes velas.")
        return

    cierres = [v["close"] for v in velas]
    actual = velas[-1]
    precio = actual["close"]

    if estado["ultima_vela"] == actual["time"]:
        print("Esta vela ya fue analizada.")
        return

    estado["ultima_vela"] = actual["time"]

    ema20 = calcular_ema(cierres[-100:], 20)
    ema200 = calcular_ema(cierres, 200)

    # RSI de 14 periodos
    cambios = [
        cierres[i] - cierres[i - 1]
        for i in range(len(cierres) - 14, len(cierres))
    ]

    ganancias = [max(x, 0) for x in cambios]
    perdidas = [abs(min(x, 0)) for x in cambios]

    promedio_g = sum(ganancias) / 14
    promedio_p = sum(perdidas) / 14

    if promedio_p == 0:
        rsi = 100
    else:
        rsi = 100 - (100 / (1 + promedio_g / promedio_p))

    posicion = estado["posicion"]

    # CIERRE SIMULADO
    if posicion:
        if actual["low"] <= posicion["stop"]:
            salida = posicion["stop"]
            resultado = (salida - posicion["entrada"]) * posicion["cantidad"]
            estado["saldo"] += posicion["cantidad"] * salida
            estado["saldo"] += resultado * 0  # Sin orden real
            registrar_operacion({
                "fecha": datetime.now(timezone.utc).isoformat(),
                "resultado_usdt": round(resultado, 4),
                "motivo": "STOP"
            })
            estado["posicion"] = None

        elif actual["high"] >= posicion["objetivo"]:
            salida = posicion["objetivo"]
            resultado = (salida - posicion["entrada"]) * posicion["cantidad"]
            estado["saldo"] += posicion["cantidad"] * salida
            registrar_operacion({
                "fecha": datetime.now(timezone.utc).isoformat(),
                "resultado_usdt": round(resultado, 4),
                "motivo": "OBJETIVO"
            })
            estado["posicion"] = None

    # ENTRADA SIMULADA
    if estado["posicion"] is None:
        tendencia = precio > ema200 and ema20 > ema200
        senal = tendencia and precio > ema20 and 45 <= rsi <= 65

        if senal:
            stop = precio * 0.97
            objetivo = precio * 1.06
            riesgo_usdt = estado["saldo"] * RIESGO
            cantidad = riesgo_usdt / (precio - stop)

            cantidad = min(cantidad, (estado["saldo"] * 0.20) / precio)

            estado["saldo"] -= cantidad * precio

            estado["posicion"] = {
                "entrada": precio,
                "cantidad": cantidad,
                "stop": stop,
                "objetivo": objetivo
            }

            print("COMPRA SIMULADA:", precio)

    guardar_estado(estado)

    print("BTC:", precio)
    print("RSI:", round(rsi, 2))
    print("EMA20:", round(ema20, 2))
    print("EMA200:", round(ema200, 2))
    print("Saldo virtual:", round(estado["saldo"], 2))


if __name__ == "__main__":
    ejecutar()
      
