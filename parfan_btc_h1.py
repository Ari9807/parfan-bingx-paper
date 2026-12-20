# -*- coding: utf-8 -*-
"""Parfan BTC H1 structural chart test. Informational only; never trades."""
import json, os, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

BASE = "https://open-api.bingx.com/openApi/swap/v3/quote/klines"
SYMBOL = "BTC-USDT"
TZ = timezone(timedelta(hours=-3))
LEFT = RIGHT = 2
COUNT = 100
INTERVAL = "1h"
INTERVAL_MS = 3_600_000

def fetch():
    q = urllib.parse.urlencode({"symbol": SYMBOL, "interval": INTERVAL, "limit": 250})
    req = urllib.request.Request(BASE + "?" + q, headers={"User-Agent": "ParfanBTC-H1/1.0"})
    with urllib.request.urlopen(req, timeout=25) as r:
        payload = json.loads(r.read().decode())
    if payload.get("code") != 0:
        raise RuntimeError(f"BingX H1: {payload}")
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    rows = {}
    for row in payload.get("data", []):
        if isinstance(row, dict):
            t = int(row.get("time", row.get("openTime", 0)))
            c = {"time": t, "open": float(row["open"]), "high": float(row["high"]),
                 "low": float(row["low"]), "close": float(row["close"])}
            end = t + INTERVAL_MS
        else:
            t = int(row[0])
            c = {"time": t, "open": float(row[1]), "high": float(row[2]),
                 "low": float(row[3]), "close": float(row[4])}
            end = int(row[6]) + 1 if len(row) > 6 else t + INTERVAL_MS
        if end <= now:
            rows[t] = c
    data = [rows[k] for k in sorted(rows)]
    if len(data) < 80:
        raise RuntimeError(f"Velas H1 cerradas insuficientes: {len(data)}")
    return data

def pivots(data):
    hi, lo = [], []
    for i in range(LEFT, len(data)-RIGHT):
        h, l = data[i]["high"], data[i]["low"]
        if all(h > data[j]["high"] for j in range(i-LEFT, i+RIGHT+1) if j != i):
            hi.append((i, h))
        if all(l < data[j]["low"] for j in range(i-LEFT, i+RIGHT+1) if j != i):
            lo.append((i, l))
    return hi, lo

def analyze(data):
    highs, lows = pivots(data)
    events, bias = [], None
    used_h = used_l = -1
    last_h = last_l = None
    for i, c in enumerate(data):
        confirmed_h = [p for p in highs if p[0] + RIGHT <= i]
        confirmed_l = [p for p in lows if p[0] + RIGHT <= i]
        if confirmed_h: last_h = confirmed_h[-1]
        if confirmed_l: last_l = confirmed_l[-1]
        up = last_h and last_h[0] > used_h and i > last_h[0] + RIGHT and c["close"] > last_h[1]
        down = last_l and last_l[0] > used_l and i > last_l[0] + RIGHT and c["close"] < last_l[1]
        if up and (not down or c["close"] >= c["open"]):
            direction = "ALCISTA"
            kind = "CHoCH" if bias == "BAJISTA" else "BOS"
            events.append({"type":kind,"direction":direction,"level":last_h[1],
                           "pivot_index":last_h[0],"break_index":i})
            bias, used_h = direction, last_h[0]
        elif down:
            direction = "BAJISTA"
            kind = "CHoCH" if bias == "ALCISTA" else "BOS"
            events.append({"type":kind,"direction":direction,"level":last_l[1],
                           "pivot_index":last_l[0],"break_index":i})
            bias, used_l = direction, last_l[0]
    if bias is None:
        bias = "ALCISTA" if data[-1]["close"] >= data[-25]["close"] else "BAJISTA"
    latest = {}
    for e in events:
        latest[e["type"]] = e
    price = data[-1]["close"]
    resistances = [p for p in highs if p[1] > price]
    supports = [p for p in lows if p[1] < price]
    target = min(resistances, key=lambda p:p[1]) if bias == "ALCISTA" and resistances else None
    if bias == "BAJISTA" and supports:
        target = max(supports, key=lambda p:p[1])
    return {"bias":bias,"events":latest,"target":target}

def draw(data, state):
    view = data[-COUNT:]
    offset = len(data)-len(view)
    fig = plt.figure(figsize=(9,16), facecolor="#000000")
    ax = fig.add_axes([.045,.105,.79,.79])
    ax.set_facecolor("#050505")
    bias = state["bias"]
    color = "#00d7a0" if bias == "ALCISTA" else "#ff5368"
    fig.text(.045,.965,"BTC/USDT  ·  PERPETUAL",color="#e8e8e8",fontsize=18,weight="bold",ha="left")
    fig.text(.045,.928,f"H1  |  ESTRUCTURA {bias}",color=color,fontsize=20,weight="bold",ha="left",
             bbox=dict(boxstyle="round,pad=.42",fc="#101010",ec=color,lw=1.8))
    fig.text(.955,.965,"PARFAN",color="#89949b",fontsize=11,weight="bold",ha="right")
    for j,c in enumerate(view):
        up = c["close"] >= c["open"]
        col = "#26c6da" if up else "#ff6675"
        ax.vlines(j,c["low"],c["high"],color=col,lw=1.0,zorder=3)
        bottom=min(c["open"],c["close"])
        height=max(abs(c["close"]-c["open"]),data[-1]["close"]*.000006)
        ax.add_patch(Rectangle((j-.27,bottom),.54,height,facecolor="#050505",
                               edgecolor=col,linewidth=1.0,zorder=4))
    # Latest confirmed CHoCH and BOS only; each level spans pivot to its confirmed break.
    for kind in ("CHoCH","BOS"):
        e=state["events"].get(kind)
        if not e: continue
        x0=e["pivot_index"]-offset
        x1=e["break_index"]-offset
        if x1 < 0 or x0 >= len(view): continue
        x0=max(0,x0); x1=min(len(view)-1,x1)
        col="#65d98b" if kind=="CHoCH" else "#26c6da"
        ax.plot([x0,x1],[e["level"],e["level"]],color=col,lw=2.0,zorder=6)
        ax.annotate(kind,xy=((x0+x1)/2,e["level"]),xytext=(0,8),textcoords="offset points",
                    color=col,fontsize=13,weight="bold",ha="center",
                    bbox=dict(fc="#050505",ec="none",alpha=.94,pad=1.5),zorder=7)
        # Value tag on the right price scale.
        ax.annotate(f"{e['level']:,.1f}",xy=(1.0,e["level"]),xycoords=("axes fraction","data"),
                    xytext=(12,0),textcoords="offset points",ha="left",va="center",
                    color="#061015",fontsize=12,weight="bold",clip_on=False,
                    bbox=dict(boxstyle="square,pad=.32",fc=col,ec=col))
    # Next significant level in trend direction: dotted resistance for bullish, support for bearish.
    target=state["target"]
    if target:
        y=target[1]
        ax.axhline(y,color="#f0f0f0",lw=1.5,ls=(0,(1,3)),alpha=.95,zorder=2)
        label="PRÓXIMA RESISTENCIA" if bias=="ALCISTA" else "PRÓXIMO SOPORTE"
        ax.annotate(label,xy=(.18,y),xycoords=("axes fraction","data"),xytext=(0,9),
                    textcoords="offset points",color="#f0f0f0",fontsize=12,weight="bold",
                    bbox=dict(fc="#050505",ec="none",alpha=.9,pad=1.2))
        ax.annotate(f"{y:,.1f}",xy=(1.0,y),xycoords=("axes fraction","data"),xytext=(12,0),
                    textcoords="offset points",ha="left",va="center",color="#050505",
                    fontsize=12,weight="bold",clip_on=False,
                    bbox=dict(boxstyle="square,pad=.32",fc="#f0f0f0",ec="#f0f0f0"))
    price=data[-1]["close"]
    ax.axhline(price,color="#d0d0d0",lw=.7,alpha=.6,ls=(0,(2,3)))
    ax.annotate(f"{price:,.1f}",xy=(1.0,price),xycoords=("axes fraction","data"),
                xytext=(12,0),textcoords="offset points",ha="left",va="center",
                color="#071018",fontsize=13,weight="bold",clip_on=False,
                bbox=dict(boxstyle="square,pad=.38",fc="#00d7a0",ec="#00d7a0"))
    ax.set_xlim(-1,len(view)); ax.margins(y=.10)
    ax.grid(True,color="#555555",alpha=.45,linewidth=.65)
    ax.yaxis.tick_right()
    ax.tick_params(axis="y",colors="#e0e0e0",labelsize=17,pad=12,left=False,right=True,
                   labelleft=False,labelright=True,length=0)
    ax.yaxis.set_major_locator(plt.MaxNLocator(nbins=12))
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda v,p:f"{v:,.1f}"))
    ticks=list(range(0,len(view),max(1,len(view)//5)))
    ax.set_xticks(ticks)
    ax.set_xticklabels([datetime.fromtimestamp(view[i]["time"]/1000,TZ).strftime("%d/%m")
                        for i in ticks],color="#bdbdbd",fontsize=11)
    ax.tick_params(axis="x",length=0,pad=9)
    for side in ("top","left","bottom"): ax.spines[side].set_visible(False)
    ax.spines["right"].set_color("#777777")
    stamp=datetime.now(TZ).strftime("%d/%m/%Y  %H:%M:%S  UTC-3")
    fig.text(.045,.065,stamp,color="#9a9a9a",fontsize=10,ha="left")
    fig.text(.955,.065,"PARFAN BTC",color="#9a9a9a",fontsize=10,weight="bold",ha="right")
    out="parfan_btc_h1.png"
    fig.savefig(out,dpi=180,facecolor=fig.get_facecolor())
    plt.close(fig)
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
    target=state["target"]
    target_text=(f"Próximo nivel: {target[1]:,.1f}" if target else "Próximo nivel: no hay pivote confirmado en el rango")
    events=state["events"]
    lines=[]
    for k in ("CHoCH","BOS"):
        e=events.get(k)
        if e: lines.append(f"{k}: {e['level']:,.1f}")
    caption=f"PARFAN BTC H1 · PRUEBA\nEstructura: {state['bias']}\nPrecio actual (última H1 cerrada): {data[-1]['close']:,.1f}\n"+target_text
    if lines: caption+="\n"+" | ".join(lines)
    send_photo(path,caption)
    print(caption)
if __name__=="__main__": main()

# Workflow trigger commit: H1 visual test.
