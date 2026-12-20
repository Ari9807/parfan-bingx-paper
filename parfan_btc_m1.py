# -*- coding: utf-8 -*-
"""Parfan BTC M1: análisis estructural BOS/CHoCH. Solo alertas; no opera."""
import json, os, time, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

BASE = "https://open-api.bingx.com/openApi/swap/v3/quote/klines"
SYMBOL = "BTC-USDT"
STATE = "parfan_m1_state.json"
IMAGE = "parfan_btc_m1.png"
INTERVAL_MS = 60_000
TZ = timezone(timedelta(hours=-3))
LEFT = RIGHT = 2
CANDLES = 90

def fetch():
    q = urllib.parse.urlencode({"symbol": SYMBOL, "interval": "1m", "limit": 250})
    req = urllib.request.Request(BASE + "?" + q, headers={"User-Agent":"ParfanM1/1.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        payload = json.loads(r.read().decode())
    if payload.get("code") != 0:
        raise RuntimeError(f"BingX: {payload}")
    now = int(datetime.now(timezone.utc).timestamp()*1000)
    out = {}
    for row in payload.get("data", []):
        if isinstance(row, dict):
            t = int(row.get("time", row.get("openTime", 0)))
            c = {"time":t,"open":float(row["open"]),"high":float(row["high"]),
                 "low":float(row["low"]),"close":float(row["close"])}
            close_time = t + INTERVAL_MS
        else:
            t = int(row[0]); c={"time":t,"open":float(row[1]),"high":float(row[2]),
                "low":float(row[3]),"close":float(row[4])}
            close_time = int(row[6])+1 if len(row)>6 else t+INTERVAL_MS
        if close_time <= now: out[t]=c
    data=[out[k] for k in sorted(out)]
    if len(data)<80: raise RuntimeError(f"Velas cerradas insuficientes: {len(data)}")
    return data

def pivots(data):
    hi=[]; lo=[]
    for i in range(LEFT, len(data)-RIGHT):
        h,l=data[i]["high"],data[i]["low"]
        if all(h>data[j]["high"] for j in range(i-LEFT,i+RIGHT+1) if j!=i): hi.append((i,h))
        if all(l<data[j]["low"] for j in range(i-LEFT,i+RIGHT+1) if j!=i): lo.append((i,l))
    return hi,lo

def analyze(data):
    highs,lows=pivots(data)
    bias="LATERAL"; event=None; used_h=-1; used_l=-1
    last_h=None; last_l=None
    # Procesa solo pivotes ya confirmados y cierres posteriores.
    for i,c in enumerate(data):
        hs=[p for p in highs if p[0]+RIGHT<=i]
        ls=[p for p in lows if p[0]+RIGHT<=i]
        if hs: last_h=hs[-1]
        if ls: last_l=ls[-1]
        if last_h and last_h[0]>used_h and i>last_h[0]+RIGHT and c["close"]>last_h[1]:
            newbias="ALCISTA"
            kind="CHoCH" if bias=="BAJISTA" else "BOS"
            if bias=="LATERAL": kind="BOS"
            # BOS estructural: mecha extrema del impulso previo a la ruptura.
            start=max(0,last_h[0]-RIGHT)
            impulse=min(range(start,last_h[0]+1), key=lambda x:data[x]["low"])
            event={"type":kind,"direction":newbias,"level":last_h[1],
                   "break_index":i,"break_time":c["time"],
                   "bos_index":impulse,"bos_level":data[impulse]["low"]}
            bias=newbias; used_h=last_h[0]
        if last_l and last_l[0]>used_l and i>last_l[0]+RIGHT and c["close"]<last_l[1]:
            newbias="BAJISTA"
            kind="CHoCH" if bias=="ALCISTA" else "BOS"
            if bias=="LATERAL": kind="BOS"
            start=max(0,last_l[0]-RIGHT)
            impulse=max(range(start,last_l[0]+1), key=lambda x:data[x]["high"])
            event={"type":kind,"direction":newbias,"level":last_l[1],
                   "break_index":i,"break_time":c["time"],
                   "bos_index":impulse,"bos_level":data[impulse]["high"]}
            bias=newbias; used_l=last_l[0]
    return {"bias":bias,"event":event,"highs":highs,"lows":lows}

def draw(data, st):
    view=data[-CANDLES:]; offset=len(data)-len(view); price=data[-1]["close"]
    fig,ax=plt.subplots(figsize=(9,12),facecolor="#050b13")
    ax.set_facecolor("#07131f")
    fig.text(.5,.965,"BTC/USDT",ha="center",color="white",fontsize=25,weight="bold")
    fig.text(.5,.925,"ANÁLISIS DE ESTRUCTURA",ha="center",color="#d9f3ff",fontsize=15,weight="bold")
    color="#00e676" if st["bias"]=="ALCISTA" else "#ff4055" if st["bias"]=="BAJISTA" else "#ffd43b"
    fig.text(.5,.875,st["bias"],ha="center",color=color,fontsize=23,weight="bold",
             bbox=dict(boxstyle="round,pad=.45",fc="#101b2b",ec=color,lw=2))
    fig.text(.5,.835,"TEMPORALIDAD M1",ha="center",color="#8feaff",fontsize=12,weight="bold")
    for j,c in enumerate(view):
        up=c["close"]>=c["open"]; col="#00df82" if up else "#ff4055"
        ax.vlines(j,c["low"],c["high"],color=col,lw=1.1)
        ax.add_patch(Rectangle((j-.3,min(c["open"],c["close"])),.6,
            max(abs(c["close"]-c["open"]),price*.00001),facecolor=col,edgecolor=col))
    ev=st["event"]
    if ev:
        bx=ev["break_index"]-offset
        if 0<=bx<len(view):
            ax.plot([max(0,bx-5),bx],[ev["level"],ev["level"]],color="#ff58e8",lw=2)
            ax.text(max(0,bx-5),ev["level"]," CHoCH" if ev["type"]=="CHoCH" else " BOS nivel roto",
                    color="#ff8bea",fontsize=9,va="bottom")
        sx=ev["bos_index"]-offset
        if sx<0: sx=0
        bc="#00dfb0" if ev["direction"]=="ALCISTA" else "#ff4055"
        ax.plot([sx,len(view)-1],[ev["bos_level"],ev["bos_level"]],color=bc,lw=2)
        ax.text(len(view)-1,ev["bos_level"],f" BOS {ev['bos_level']:,.2f}",
                color=bc,fontsize=10,ha="right",va="bottom")
    ax.axhline(price,color="#ffffff",lw=.8,alpha=.55,ls=":")
    ax.text(len(view)-1,price,f"  {price:,.2f}",color="white",fontsize=12,
            ha="right",va="bottom",weight="bold")
    ax.set_xlim(-1,len(view)+2); ax.grid(alpha=.12,color="#9cc5dc")
    ax.tick_params(axis="x",bottom=False,labelbottom=False)
    ax.tick_params(axis="y",colors="#d5e6f2",labelsize=10,left=False,right=True,
                   labelleft=False,labelright=True)
    ax.yaxis.tick_right()
    for sp in ax.spines.values(): sp.set_color("#13bdf5")
    ax.set_title("BTC-USDT · velas de 1 minuto cerradas",color="#d9f3ff",pad=14)
    stamp=datetime.now(TZ).strftime("%d/%m/%Y  %H:%M:%S (UTC-3)")
    fig.text(.5,.035,stamp+"  ·  Análisis informativo; no ejecuta operaciones",
             ha="center",color="#9bb8ca",fontsize=9)
    fig.subplots_adjust(left=.06,right=.91,top=.78,bottom=.09)
    fig.savefig(IMAGE,dpi=160,facecolor=fig.get_facecolor())
    plt.close(fig)

def send_photo(caption):
    token=os.environ.get("TELEGRAM_BOT_TOKEN"); chat=os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat: raise RuntimeError("Faltan TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID")
    boundary="----ParfanM1Boundary"; body=bytearray()
    for k,v in {"chat_id":chat,"caption":caption}.items():
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    with open(IMAGE,"rb") as f: photo=f.read()
    body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{IMAGE}\"\r\nContent-Type: image/png\r\n\r\n".encode())
    body.extend(photo); body.extend(f"\r\n--{boundary}--\r\n".encode())
    req=urllib.request.Request(f"https://api.telegram.org/bot{token}/sendPhoto",data=bytes(body),
        headers={"Content-Type":f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req,timeout=25) as r: result=json.loads(r.read().decode())
    if not result.get("ok"): raise RuntimeError(f"Telegram: {result}")

def main():
    data=fetch(); st=analyze(data)
    old={}
    try:
        with open(STATE,encoding="utf-8") as f: old=json.load(f)
    except (OSError,json.JSONDecodeError): pass
    ev=st["event"]
    key=f"{ev['type']}:{ev['direction']}:{ev['break_time']}" if ev else None
    changed=(key is not None and key!=old.get("event_key")) or st["bias"]!=old.get("bias")
    forced=os.environ.get("FORCE_TELEGRAM_TEST","").lower()=="true"
    if changed or forced:
        draw(data,st)
        if forced: caption="PARFAN BTC M1 · PRUEBA DE IMAGEN\n"+st["bias"]+" · "+f"Precio: {data[-1]['close']:,.2f}"
        else: caption=f"PARFAN BTC M1 · {ev['type']} {ev['direction']}\nPrecio: {data[-1]['close']:,.2f}\nNivel CHoCH: {ev['level']:,.2f}\nBOS / invalidación: {ev['bos_level']:,.2f}"
        send_photo(caption); print("Imagen enviada a Telegram.")
    else: print("Sin evento estructural nuevo; no se envía imagen.")
    with open(STATE,"w",encoding="utf-8") as f:
        json.dump({"bias":st["bias"],"event_key":key or old.get("event_key")},f,indent=2)

if __name__=="__main__": main()
