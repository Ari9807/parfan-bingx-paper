#!/usr/bin/env python3
# BTC TREND ANALYZER — BTC/USDT, M1/M5/M15/H1. No trading or orders.
import json, os, time, urllib.parse, urllib.request
from pathlib import Path
from datetime import datetime, timezone

BASE="https://open-api.bingx.com/openApi/swap/v3/quote/klines"
TFS={"M1":("1m",60000),"M5":("5m",300000),"M15":("15m",900000),"H1":("1h",3600000)}
STATE=Path("btc_trend_state.json")
SNAPSHOT_FLAG=Path("btc_trend_send_snapshot.flag")
TOKEN=os.environ["TELEGRAM_BOT_TOKEN"]; CHAT=os.environ["TELEGRAM_CHAT_ID"]

def get(url):
    req=urllib.request.Request(url,headers={"User-Agent":"BTC-Trend-Analyzer/1.0"})
    last_error = None
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req,timeout=25) as r:
                payload = json.loads(r.read())
            if payload.get("code") in (100410, 100429):
                raise RuntimeError(str(payload))
            return payload
        except Exception as exc:
            last_error = exc
            if attempt == 5:
                break
            delay = min(30, 3 * (2 ** attempt))
            print("BingX limit/error; retry " + str(attempt+1) + "/5 in " + str(delay) + "s: " + str(exc), flush=True)
            time.sleep(delay)
    raise RuntimeError("BingX no respondió tras 6 intentos: " + str(last_error))

def candles(interval,ms):
    q=urllib.parse.urlencode({"symbol":"BTC-USDT","interval":interval,"limit":300})
    p=get(BASE+"?"+q)
    if p.get("code") not in (0,"0",None): raise RuntimeError(str(p))
    out=[]
    for x in p.get("data",[]):
        if isinstance(x,dict):
            t=int(x.get("time",x.get("openTime",0)))
            o,h,l,c=[float(x[k]) for k in ("open","high","low","close")]
        else:
            t=int(x[0]); o,h,l,c=map(float,x[1:5])
        if t+ms<=int(time.time()*1000): out.append({"t":t,"o":o,"h":h,"l":l,"c":c})
    out.sort(key=lambda z:z["t"])
    if len(out)<50: raise RuntimeError(f"Velas cerradas insuficientes: {interval}")
    return out

def pivots(cs):
    hs=[]; ls=[]
    for i in range(3,len(cs)-3):
        if all(cs[i]["h"]>cs[j]["h"] for j in range(i-3,i+4) if j!=i): hs.append((i,cs[i]["h"]))
        if all(cs[i]["l"]<cs[j]["l"] for j in range(i-3,i+4) if j!=i): ls.append((i,cs[i]["l"]))
    return hs,ls

def analyze(cs):
    highs, lows = pivots(cs)
    events = []

    # Un swing solo queda disponible cuando ya cerraron sus 3 velas derechas.
    for i in range(1, len(cs)):
        available_highs = [p for p in highs if p[0] + 3 < i]
        available_lows = [p for p in lows if p[0] + 3 < i]

        if available_highs:
            _, swing_high = available_highs[-1]
            if cs[i-1]["c"] <= swing_high < cs[i]["c"]:
                # En CHoCH alcista, el nivel protegido es el último mínimo
                # confirmado ANTES de la ruptura alcista.
                protected = available_lows[-1][1] if available_lows else None
                events.append((i, "ALCISTA", protected, swing_high))

        if available_lows:
            _, swing_low = available_lows[-1]
            if cs[i-1]["c"] >= swing_low > cs[i]["c"]:
                # En CHoCH bajista, el nivel protegido es el último máximo
                # confirmado ANTES del BOS bajista, no un máximo posterior.
                protected = available_highs[-1][1] if available_highs else None
                events.append((i, "BAJISTA", protected, swing_low))

    if events:
        _, trend, protected_level, _ = events[-1]
        level = protected_level
    else:
        # Sin ruptura detectada en el histórico: estimar sesgo por secuencia
        # de dos máximos y dos mínimos confirmados, sin llamarlo CHoCH.
        trend = "LATERAL"
        level = None
        if len(highs) >= 2 and len(lows) >= 2:
            if highs[-1][1] > highs[-2][1] and lows[-1][1] > lows[-2][1]:
                trend = "ALCISTA"
                level = lows[-1][1]
            elif highs[-1][1] < highs[-2][1] and lows[-1][1] < lows[-2][1]:
                trend = "BAJISTA"
                level = highs[-1][1]

    return {
        "trend": trend,
        "level": level,
        "close": cs[-1]["c"],
        "candle_time": cs[-1]["t"],
    }

def render(results):
    from PIL import Image,ImageDraw,ImageFont
    W,H=1200,1320; im=Image.new("RGB",(W,H),(3,8,18)); d=ImageDraw.Draw(im)
    white=(245,249,255); blue=(0,145,255); cyan=(0,220,255); green=(0,235,105); red=(255,60,65)
    def f(n): return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",n)
    def center(s,y,font,color):
        b=d.textbbox((0,0),s,font=font); d.text(((W-b[2]+b[0])/2,y),s,font=font,fill=color)
    d.rounded_rectangle((18,18,1182,1302),radius=38,outline=blue,width=5)
    d.rounded_rectangle((27,27,1173,1293),radius=34,outline=cyan,width=2)
    center("BTC TREND ANALYZER",42,f(54),white)
    center("BTC/USDT  •  CAMBIOS DE ESTRUCTURA",142,f(36),white)
    d.rounded_rectangle((185,220,1015,292),radius=24,outline=cyan,width=4)
    center("ESTADO ACTUAL DE TENDENCIAS",233,f(31),(210,240,255))
    d.rounded_rectangle((48,325,1152,425),radius=20,fill=(7,19,35),outline=(90,135,165),width=2)
    d.line((350,325,350,425),fill=(80,130,160),width=2); d.line((710,325,710,425),fill=(80,130,160),width=2)
    d.text((70,354),"TEMPORALIDAD",font=f(25),fill=white); d.text((430,354),"TENDENCIA",font=f(27),fill=white)
    d.text((754,344),"NIVEL DE RUPTURA",font=f(24),fill=white); d.text((754,380),"PARA CAMBIO DE ESTRUCTURA",font=f(17),fill=white)
    for i,tf in enumerate(("M1","M5","M15","H1")):
        y=445+i*195; r=results[tf]; trend=r["trend"]
        d.rounded_rectangle((48,y,1152,y+176),radius=24,fill=(4,12,24),outline=blue,width=3)
        d.rounded_rectangle((62,y+15,330,y+160),radius=20,fill=(5,24,46),outline=blue,width=4)
        b=d.textbbox((0,0),tf,font=f(66)); d.text((196-(b[2]-b[0])/2,y+47),tf,font=f(66),fill=white)
        color=green if trend=="ALCISTA" else red if trend=="BAJISTA" else (185,195,210)
        if trend=="LATERAL":
            d.text((395,y+65),"LATERAL",font=f(32),fill=color)
            d.text((755,y+65),"Sin ruptura confirmada",font=f(22),fill=color)
            continue
        d.rounded_rectangle((365,y+22,700,y+154),radius=22,fill=(5,20,20) if trend=="ALCISTA" else (28,8,12),outline=color,width=5)
        d.text((390,y+50),"↗" if trend=="ALCISTA" else "↘",font=f(58),fill=color)
        d.text((480,y+63),trend,font=f(33),fill=white)
        label="Ruptura bajista:" if trend=="ALCISTA" else "Ruptura alcista:"
        lc=red if trend=="ALCISTA" else green
        d.text((750,y+32),label,font=f(27),fill=lc)
        val="N/D" if r["level"] is None else f"{r['level']:,.1f}"
        d.text((770,y+78),("▼ " if trend=="ALCISTA" else "▲ ")+val,font=f(42),fill=white)
    center("BTC-USDT • SOLO VELAS CERRADAS • ALERTA DE CAMBIO CONFIRMADO",1240,f(18),(160,195,220))
    im.save("btc_trend_alert.jpg",quality=95)

def send_photo(path,caption):
    boundary="----BTCTrendBoundary7MA4YWxkTrZu0gW"; body=bytearray()
    for k,v in {"chat_id":CHAT,"caption":caption}.items():
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{path.name}\"\r\nContent-Type: image/jpeg\r\n\r\n".encode())
    body.extend(path.read_bytes()); body.extend(f"\r\n--{boundary}--\r\n".encode())
    req=urllib.request.Request(f"https://api.telegram.org/bot{TOKEN}/sendPhoto",data=bytes(body),headers={"Content-Type":f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req,timeout=30) as r: result=json.loads(r.read())
    if not result.get("ok"): raise RuntimeError(str(result))

def main():
    state=json.loads(STATE.read_text()) if STATE.exists() else {}
    old=state.get("timeframes",{}); results={}; changed=[]
    for tf,(interval,ms) in TFS.items():
        r=analyze(candles(interval,ms))
        # Nivel estructural H1 definido por el usuario: mantener 44.000
        # como invalidación bajista mientras H1 conserve sesgo alcista.
        if tf == "H1" and r["trend"] == "ALCISTA":
            r["level"] = 44000.0
        results[tf]=r
        time.sleep(2)  # espaciar consultas para respetar el límite de BingX
        before=old.get(tf,{}).get("trend")
        if before in ("ALCISTA","BAJISTA") and r["trend"] in ("ALCISTA","BAJISTA") and before!=r["trend"]:
            changed.append(f"{tf}: {before} → {r['trend']} | nivel: {r['level']}")
    # First run establishes baseline and deliberately sends no false alert.
    state={"timeframes":{tf:{**r,"trend":r["trend"],"updated_at":datetime.now(timezone.utc).isoformat()} for tf,r in results.items()}}
    STATE.write_text(json.dumps(state,indent=2)+"\n")
    for tf,r in results.items(): print(tf,r)
    snapshot = SNAPSHOT_FLAG.exists()
    if changed or snapshot:
        render(results)
        lines = ["BTC/USDT — " + ("ACTUALIZACIÓN DE TENDENCIAS" if snapshot else "CAMBIO DE TENDENCIA CONFIRMADO")]
        for tf in ("M1","M5","M15","H1"):
            r = results[tf]
            level = "N/D" if r["level"] is None else format(r["level"], ",.1f")
            lines.append("{}: {} | nivel de ruptura: {} | último cierre: {}".format(tf, r["trend"], level, format(r["close"], ",.1f")))
        if changed and not snapshot:
            lines.extend(changed)
        lines.append("Datos calculados con velas cerradas; las mechas no confirman rupturas.")
        send_photo(Path("btc_trend_alert.jpg"),"\n".join(lines))
        SNAPSHOT_FLAG.unlink(missing_ok=True)
        print("Imagen actualizada enviada a Telegram.")
    else: print("Sin cambios confirmados; no se envía alerta.")

if __name__=="__main__": main()
