# -*- coding: utf-8 -*-
"""Parfan BTC H1. Estructura BOS/CHoCH, solo informativo; no opera."""
import json, os, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

BASE="https://open-api.bingx.com/openApi/swap/v3/quote/klines"
SYMBOL="BTC-USDT"
TZ=timezone(timedelta(hours=-3))
LEFT=RIGHT=2
INTERVAL="1h"
INTERVAL_MS=3_600_000
CANDLES=72

def fetch():
    q=urllib.parse.urlencode({"symbol":SYMBOL,"interval":INTERVAL,"limit":250})
    req=urllib.request.Request(BASE+"?"+q,headers={"User-Agent":"ParfanBTC-H1/2.0"})
    with urllib.request.urlopen(req,timeout=25) as r: payload=json.loads(r.read().decode())
    if payload.get("code")!=0: raise RuntimeError(f"BingX H1: {payload}")
    now=int(datetime.now(timezone.utc).timestamp()*1000); rows={}
    for row in payload.get("data",[]):
        if isinstance(row,dict):
            t=int(row.get("time",row.get("openTime",0)))
            c={"time":t,"open":float(row["open"]),"high":float(row["high"]),"low":float(row["low"]),"close":float(row["close"])}
            end=t+INTERVAL_MS
        else:
            t=int(row[0]); c={"time":t,"open":float(row[1]),"high":float(row[2]),"low":float(row[3]),"close":float(row[4])}
            end=int(row[6])+1 if len(row)>6 else t+INTERVAL_MS
        if end<=now: rows[t]=c
    data=[rows[k] for k in sorted(rows)]
    if len(data)<80: raise RuntimeError(f"Velas H1 cerradas insuficientes: {len(data)}")
    return data

def pivots(data):
    highs=[]; lows=[]
    for i in range(LEFT,len(data)-RIGHT):
        h=data[i]["high"]; l=data[i]["low"]
        if all(h>data[j]["high"] for j in range(i-LEFT,i+RIGHT+1) if j!=i): highs.append((i,h))
        if all(l<data[j]["low"] for j in range(i-LEFT,i+RIGHT+1) if j!=i): lows.append((i,l))
    return highs,lows

def analyze(data):
    highs,lows=pivots(data)
    events=[]; bias=None; used_h=used_l=-1; last_h=last_l=None
    for i,c in enumerate(data):
        hs=[p for p in highs if p[0]+RIGHT<=i]
        ls=[p for p in lows if p[0]+RIGHT<=i]
        if hs: last_h=hs[-1]
        if ls: last_l=ls[-1]
        up=last_h and last_h[0]>used_h and i>last_h[0]+RIGHT and c["close"]>last_h[1]
        down=last_l and last_l[0]>used_l and i>last_l[0]+RIGHT and c["close"]<last_l[1]
        if up and (not down or c["close"]>=c["open"]):
            direction="ALCISTA"; kind="CHoCH" if bias=="BAJISTA" else "BOS"
            events.append({"type":kind,"direction":direction,"level":last_h[1],"pivot":last_h[0],"break":i})
            bias=direction; used_h=last_h[0]
        elif down:
            direction="BAJISTA"; kind="CHoCH" if bias=="ALCISTA" else "BOS"
            events.append({"type":kind,"direction":direction,"level":last_l[1],"pivot":last_l[0],"break":i})
            bias=direction; used_l=last_l[0]
    if bias is None:
        bias="ALCISTA" if data[-1]["close"]>=data[-25]["close"] else "BAJISTA"
    # Solo el último CHoCH y el BOS posterior más reciente de la estructura vigente.
    flips=[(n,e) for n,e in enumerate(events) if e["type"]=="CHoCH"]
    active_start=flips[-1][0] if flips else 0
    current=[e for e in events[active_start:] if e["direction"]==bias]
    choch=next((e for e in reversed(current) if e["type"]=="CHoCH"),None)
    bos=next((e for e in reversed(current) if e["type"]=="BOS"),None)
    price=data[-1]["close"]
    resistance=[p for p in highs if p[1]>price]
    support=[p for p in lows if p[1]<price]
    target=(min(resistance,key=lambda p:p[1]) if bias=="ALCISTA" and resistance else
            max(support,key=lambda p:p[1]) if bias=="BAJISTA" and support else None)
    return {"bias":bias,"choch":choch,"bos":bos,"target":target}

def draw(data,state):
    view=data[-CANDLES:]; offset=len(data)-len(view); n=len(view)
    fig=plt.figure(figsize=(9,16),facecolor="#000000")
    ax=fig.add_axes([.045,.105,.70,.79]); ax.set_facecolor("#050505")
    bias=state["bias"]; direction_color="#00d7a0" if bias=="ALCISTA" else "#ff5368"
    fig.text(.045,.965,"BTC/USDT  ·  PERPETUAL",color="#e8e8e8",fontsize=18,weight="bold",ha="left",va="center")
    fig.text(.045,.928,f"H1  |  ESTRUCTURA {bias}",color=direction_color,fontsize=21,weight="bold",ha="left",va="center",
             bbox=dict(boxstyle="round,pad=.42",fc="#080808",ec=direction_color,lw=1.8))
    fig.text(.955,.965,"PARFAN",color="#89949b",fontsize=11,weight="bold",ha="right",va="center")
    for j,c in enumerate(view):
        col="#26c6da" if c["close"]>=c["open"] else "#ff6675"
        ax.vlines(j,c["low"],c["high"],color=col,lw=1.0,zorder=3)
        body=max(abs(c["close"]-c["open"]),data[-1]["close"]*.000006)
        ax.add_patch(Rectangle((j-.25,min(c["open"],c["close"])),.5,body,facecolor="#050505",edgecolor=col,lw=1.0,zorder=4))
    # CHoCH: nivel de ruptura, trazado desde el pivote hasta la vela que lo confirma.
    e=state["choch"]
    if e:
        x0=max(0,e["pivot"]-offset); x1=min(n-1,e["break"]-offset)
        if x1>=0 and x0<n:
            col="#00d7a0" if e["direction"]=="ALCISTA" else "#ff9b55"
            ax.plot([x0,x1],[e["level"],e["level"]],color=col,lw=2.0,zorder=6)
            ax.annotate("CHoCH",xy=((x0+x1)/2,e["level"]),xytext=(0,9),textcoords="offset points",
                        color=col,fontsize=13,weight="bold",ha="center",
                        bbox=dict(fc="#050505",ec="none",alpha=.96,pad=1.5),zorder=8)
    # BOS: último quiebre de continuación de la estructura actual, extendido a la escala derecha.
    e=state["bos"]
    if e:
        x0=max(0,e["pivot"]-offset)
        col="#26c6da" if e["direction"]=="ALCISTA" else "#ff5368"
        ax.plot([x0,n+1.0],[e["level"],e["level"]],color=col,lw=2.0,zorder=6)
        ax.annotate("BOS",xy=(n-.5,e["level"]),xytext=(-4,9),textcoords="offset points",
                    color=col,fontsize=13,weight="bold",ha="right",
                    bbox=dict(fc="#050505",ec="none",alpha=.96,pad=1.5),zorder=8)
        ax.annotate(f"{e['level']:,.1f}",xy=(1.0,e["level"]),xycoords=("axes fraction","data"),
                    xytext=(12,0),textcoords="offset points",ha="left",va="center",
                    color="#061015",fontsize=13,weight="bold",clip_on=False,
                    bbox=dict(boxstyle="square,pad=.36",fc=col,ec=col),zorder=10)
    # Nivel objetivo: resistencia por encima en alcista / soporte por debajo en bajista.
    target=state["target"]
    if target:
        y=target[1]
        ax.axhline(y,color="#eeeeee",lw=1.5,ls=(0,(1,3)),alpha=.95,zorder=2)
        label="PRÓXIMA RESISTENCIA" if bias=="ALCISTA" else "PRÓXIMO SOPORTE"
        ax.annotate(label,xy=(.18,y),xycoords=("axes fraction","data"),xytext=(0,10),
                    textcoords="offset points",color="#f2f2f2",fontsize=12,weight="bold",
                    bbox=dict(fc="#050505",ec="none",alpha=.94,pad=1.4),zorder=8)
        ax.annotate(f"{y:,.1f}",xy=(1.0,y),xycoords=("axes fraction","data"),xytext=(12,0),
                    textcoords="offset points",ha="left",va="center",color="#050505",
                    fontsize=13,weight="bold",clip_on=False,
                    bbox=dict(boxstyle="square,pad=.36",fc="#f0f0f0",ec="#f0f0f0"),zorder=10)
    price=data[-1]["close"]
    ax.axhline(price,color="#bdbdbd",lw=.7,alpha=.55,ls=(0,(2,3)),zorder=1)
    ax.annotate(f"{price:,.1f}",xy=(1.0,price),xycoords=("axes fraction","data"),xytext=(12,0),
                textcoords="offset points",ha="left",va="center",color="#061015",
                fontsize=14,weight="bold",clip_on=False,
                bbox=dict(boxstyle="square,pad=.38",fc=direction_color,ec=direction_color),zorder=11)
    ax.set_xlim(-1,n+1.2); ax.margins(y=.09)
    ax.grid(True,color="#555555",alpha=.42,linewidth=.65)
    ax.yaxis.tick_right()
    ax.tick_params(axis="y",colors="#e4e4e4",labelsize=16,pad=12,left=False,right=True,labelleft=False,labelright=True,length=0)
    ax.yaxis.set_major_locator(plt.MaxNLocator(nbins=11))
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v,p:f"{v:,.1f}"))
    ticks=list(range(0,n,max(1,n//5)))
    ax.set_xticks(ticks)
    ax.set_xticklabels([datetime.fromtimestamp(view[i]["time"]/1000,TZ).strftime("%d/%m") for i in ticks],
                       color="#bdbdbd",fontsize=11)
    ax.tick_params(axis="x",length=0,pad=9)
    for side in ("top","left","bottom"): ax.spines[side].set_visible(False)
    ax.spines["right"].set_color("#777777")
    stamp=datetime.now(TZ).strftime("%d/%m/%Y  %H:%M:%S  UTC-3")
    fig.text(.045,.065,stamp,color="#9a9a9a",fontsize=10,ha="left")
    fig.text(.955,.065,"PARFAN BTC",color="#9a9a9a",fontsize=10,weight="bold",ha="right")
    out="parfan_btc_h1.png"; fig.savefig(out,dpi=180,facecolor=fig.get_facecolor()); plt.close(fig)
    return out

def send_photo(path,caption):
    token=os.environ.get("TELEGRAM_BOT_TOKEN"); chat=os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat: raise RuntimeError("Faltan secrets de Telegram")
    boundary="----ParfanH1Boundary"; body=bytearray()
    for k,v in {"chat_id":chat,"caption":caption}.items():
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    with open(path,"rb") as f: photo=f.read()
    body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{path}\"\r\nContent-Type: image/png\r\n\r\n".encode())
    body.extend(photo); body.extend(f"\r\n--{boundary}--\r\n".encode())
    req=urllib.request.Request(f"https://api.telegram.org/bot{token}/sendPhoto",data=bytes(body),
        headers={"Content-Type":f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req,timeout=30) as r: result=json.loads(r.read().decode())
    if not result.get("ok"): raise RuntimeError(f"Telegram: {result}")

def main():
    data=fetch(); state=analyze(data); path=draw(data,state)
    caption=(f"PARFAN BTC H1 · REDISEÑO\nEstructura: {state['bias']}\n"
             f"Precio actual (última vela cerrada): {data[-1]['close']:,.1f}")
    for key in ("choch","bos"):
        e=state[key]
        if e: caption+=f"\n{e['type']}: {e['level']:,.1f}" if "type" in e else f"\n{key.upper()}: {e['level']:,.1f}"
    if state["target"]: caption+=f"\nNivel objetivo: {state['target'][1]:,.1f}"
    send_photo(path,caption); print(caption)

if __name__=="__main__": main()
