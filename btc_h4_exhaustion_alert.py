import json, os, time, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

API="https://open-api.bingx.com/openApi/swap/v3/quote/klines"
TZ=timezone(timedelta(hours=-3))
STATE="btc_h4_exhaustion_state.json"
OUT="btc_h4_exhaustion.png"
SYMBOLS=["BTC-USDT","ETH-USDT","LTC-USDT","TAO-USDT","XRP-USDT","ADA-USDT"]

def fetch(symbol):
    q=urllib.parse.urlencode({"symbol":symbol,"interval":"4h","limit":250})
    req=urllib.request.Request(API+"?"+q,headers={"User-Agent":"BTC-H4-Exhaustion/1.0"})
    # Retry BingX rate limits and transient network errors with increasing delays.
    delays=(0,5,10,20)
    last_error=None
    for attempt,delay in enumerate(delays):
        if delay:
            print("RETRY",symbol,"attempt",attempt+1,"waiting",delay,"seconds")
            time.sleep(delay)
        try:
            with urllib.request.urlopen(req,timeout=25) as r:
                p=json.loads(r.read().decode())
            if p.get("code")==0:
                break
            last_error=RuntimeError(p)
            if p.get("code") not in (100410,100429):
                raise last_error
        except urllib.error.HTTPError as e:
            payload=e.read().decode(errors="replace")
            last_error=RuntimeError("HTTP %s: %s"%(e.code,payload))
            if e.code not in (429,500,502,503,504):
                raise last_error
        except (urllib.error.URLError,TimeoutError) as e:
            last_error=e
        if attempt==len(delays)-1:
            raise last_error
    else:
        raise last_error or RuntimeError("BingX request failed")
    now=int(datetime.now(timezone.utc).timestamp()*1000); rows={}
    for r in p.get("data",[]):
        if isinstance(r,dict):
            t=int(r.get("time",r.get("openTime",0))); end=int(r.get("closeTime",t+14399999))
            c={"time":t,"open":float(r["open"]),"high":float(r["high"]),"low":float(r["low"]),"close":float(r["close"]),"volume":float(r.get("volume",r.get("vol",0)) or 0)}
        else:
            t=int(r[0]); end=int(r[6]) if len(r)>6 else t+14399999
            c={"time":t,"open":float(r[1]),"high":float(r[2]),"low":float(r[3]),"close":float(r[4]),"volume":float(r[5]) if len(r)>5 else 0}
        if end<now: rows[t]=c
    d=[rows[k] for k in sorted(rows)]
    if len(d)<80: raise RuntimeError("Insufficient closed H4 candles")
    return d

def ema(v,n):
    a=2/(n+1); out=[v[0]]
    for x in v[1:]: out.append(a*x+(1-a)*out[-1])
    return out

def calc_rsi(v,n=14):
    ch=[v[i]-v[i-1] for i in range(1,len(v))]
    gains=[max(x,0) for x in ch]; losses=[max(-x,0) for x in ch]
    ag=sum(gains[:n])/n; al=sum(losses[:n])/n
    out=[None]*n
    def val(g,l): return 100 if l==0 and g>0 else 50 if l==0 else 100-100/(1+g/l)
    out.append(val(ag,al))
    for i in range(n,len(gains)):
        ag=(ag*(n-1)+gains[i])/n; al=(al*(n-1)+losses[i])/n
        out.append(val(ag,al))
    return out

def calc_atr(d,n=14):
    tr=[]
    for i,k in enumerate(d):
        prev=d[i-1]["close"] if i else k["close"]
        tr.append(max(k["high"]-k["low"],abs(k["high"]-prev),abs(k["low"]-prev)))
    out=[None]*len(d)
    if len(d)>=n:
        out[n-1]=sum(tr[:n])/n
        for i in range(n,len(d)):
            out[i]=(out[i-1]*(n-1)+tr[i])/n
    return out

def analyze(d):
    c=[x["close"] for x in d]; e8,e13,e20,e50=[ema(c,n) for n in (8,13,20,50)]
    m=[x-y for x,y in zip(ema(c,12),ema(c,26))]; s=ema(m,9); h=[x-y for x,y in zip(m,s)]
    r=calc_rsi(c); atr=calc_atr(d); i=len(c)-1
    down=m[i-1]>=s[i-1] and m[i]<s[i]; up=m[i-1]<=s[i-1] and m[i]>s[i]
    # MACD crossover must occur well away from zero after both lines
    # have moved strongly in the direction of the exhausted trend.
    macd_far=atr[i] is not None and abs(m[i])>=0.5*atr[i]
    macd_rising=m[i-1]>m[i-4] and s[i-1]>s[i-4]
    macd_falling=m[i-1]<m[i-4] and s[i-1]<s[i-4]
    # Histogram contraction shows that the prior impulse is fading.
    bull_fading=h[i-2]>h[i-1]>0
    bear_fading=h[i-2]<h[i-1]<0
    # Compare the last two prior candle bodies with the preceding three
    # in the direction of the move being exhausted.
    bull_recent=[max(0,d[j]["close"]-d[j]["open"]) for j in (i-2,i-1)]
    bull_prior=[max(0,d[j]["close"]-d[j]["open"]) for j in (i-5,i-4,i-3)]
    bear_recent=[max(0,d[j]["open"]-d[j]["close"]) for j in (i-2,i-1)]
    bear_prior=[max(0,d[j]["open"]-d[j]["close"]) for j in (i-5,i-4,i-3)]
    bull_candle_fading=(sum(bull_prior)>0 and sum(bull_recent)/2<=0.8*(sum(bull_prior)/3))
    bear_candle_fading=(sum(bear_prior)>0 and sum(bear_recent)/2<=0.8*(sum(bear_prior)/3))
    short=down and macd_far and macd_rising and bull_fading and bull_candle_fading
    long=up and macd_far and macd_falling and bear_fading and bear_candle_fading
    rsi_confirmed=(r[i]>70) if short else (r[i]<30) if long else False
    return {"side":"SHORT" if short else "LONG" if long else None,
            "cross":"BAJISTA" if down else "ALCISTA" if up else "SIN CRUCE",
            "rsi":r[i],"rsi_confirmed":rsi_confirmed,
            "m":m,"s":s,"h":h,"emas":[e8,e13,e20,e50],"r":r,
            "atr":atr[i],"macd_far":macd_far}

def chart(d,a,symbol):
    v=d[-100:]; off=len(d)-len(v); x=list(range(len(v)))
    fig,axs=plt.subplots(4,1,figsize=(10,14),sharex=True,gridspec_kw={"height_ratios":[4,1.2,1.5,1]},facecolor="#05080d")
    p,ra,ma,va=axs
    for ax in axs:
        ax.set_facecolor("#05080d"); ax.grid(True,color="#29445d",alpha=.5)
        ax.tick_params(colors="white",labelsize=8)
        for sp in ax.spines.values(): sp.set_color("#29445d")
    for j,k in enumerate(v):
        col="#00d6a0" if k["close"]>=k["open"] else "#ff5268"
        p.vlines(j,k["low"],k["high"],color=col,lw=1)
        p.bar(j,max(abs(k["close"]-k["open"]),d[-1]["close"]*.00001),bottom=min(k["open"],k["close"]),color=col,width=.58)
    cols=["#16d9ef","#f4f4f4","#ffd43b","#ff5268"]
    for z,col,n in zip(a["emas"],cols,(8,13,20,50)): p.plot(x,z[off:],color=col,lw=1.2,label="EMA "+str(n))
    p.legend(loc="upper left",ncol=4,frameon=False,labelcolor="white",fontsize=8)
    ra.plot(x,[float("nan") if z is None else z for z in a["r"][off:]],color="#bd72ff",lw=1.5)
    ra.axhline(70,color="#ff5268",ls="--"); ra.axhline(30,color="#00d6a0",ls="--"); ra.set_ylim(0,100)
    ma.plot(x,a["m"][off:],color="#18a8ff",lw=1.5,label="MACD")
    ma.plot(x,a["s"][off:],color="#ff9f43",lw=1.3,label="Señal")
    ma.bar(x,a["h"][off:],color=["#00c995" if z>=0 else "#ff5268" for z in a["h"][off:]],width=.65)
    ma.axhline(0,color="white",lw=.5); ma.legend(loc="upper left",frameon=False,labelcolor="white",fontsize=8)
    va.bar(x,[z["volume"] for z in v],color=["#00c995" if z["close"]>=z["open"] else "#ff5268" for z in v],width=.65)
    va.set_ylabel("Volumen",color="white")
    side=a["side"] or "SIN SEÑAL"; cc="#ff5268" if side=="SHORT" else "#00d6a0" if side=="LONG" else "#9aaabb"
    fig.suptitle(symbol.replace("-","/")+"  |  ALERTA H4: "+side,color=cc,fontsize=19,weight="bold")
    fig.text(.08,.955,"RSI(14): %.1f  ·  Cruce MACD: %s  ·  %s"%(a["rsi"],a["cross"],datetime.now(TZ).strftime("%d/%m/%Y %H:%M UTC-3")),color="white",fontsize=9)
    p.set_ylabel("Precio",color="white"); ra.set_ylabel("RSI",color="white"); ma.set_ylabel("MACD",color="white")
    fig.tight_layout(rect=[.04,.03,.98,.93]); fig.savefig(OUT,dpi=160,facecolor=fig.get_facecolor()); plt.close(fig)

def send(caption):
    token=os.environ.get("TELEGRAM_BOT_TOKEN"); chat=os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat: raise RuntimeError("Missing Telegram secrets")
    boundary="----BTCExhaustionBoundary"
    with open(OUT,"rb") as f: photo=f.read()
    body=bytearray()
    for k,v in {"chat_id":chat,"caption":caption}.items():
        body.extend(("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n"%(boundary,k,v)).encode())
    body.extend(("--%s\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"%s\"\r\nContent-Type: image/png\r\n\r\n"%(boundary,OUT)).encode())
    body.extend(photo); body.extend(("\r\n--%s--\r\n"%boundary).encode())
    req=urllib.request.Request("https://api.telegram.org/bot"+token+"/sendPhoto",data=bytes(body),headers={"Content-Type":"multipart/form-data; boundary="+boundary})
    with urllib.request.urlopen(req,timeout=30) as r: result=json.loads(r.read().decode())
    if not result.get("ok"): raise RuntimeError(result)

def main():
    try:
        with open(STATE,"r") as f: state=json.load(f)
    except (OSError,ValueError): state={}
    if "last_closed_candle" in state and "symbols" not in state:
        state={"symbols":{"BTC-USDT":state["last_closed_candle"]}}
    processed=state.setdefault("symbols",{})
    symbols_to_check = SYMBOLS[:1] if os.environ.get("TEST_MODE") == "true" else SYMBOLS
    for index,symbol in enumerate(symbols_to_check):
        try:
            # Space out requests to reduce BingX rate-limit responses.
            if index:
                time.sleep(3)
            d=fetch(symbol); a=analyze(d); candle=d[-1]["time"]
            last=processed.get(symbol)
            print(symbol,"H4 closed candle",candle,"MACD",a["cross"],"RSI",a["rsi"],"signal",a["side"])
            if os.environ.get("TEST_MODE") == "true":
                a["side"]="TEST"
                chart(d,a,symbol)
                send("PRUEBA VISUAL · "+symbol.replace("-","/")+" · H4\\nImagen de prueba del sistema. Los indicadores reflejan datos recientes, pero la etiqueta TEST no es una señal operativa.\\nMACD: "+a["cross"]+" · RSI(14): %.1f\\nNo entrar: esperar siempre confirmación BOS/CHoCH en M5 o M1." % a["rsi"])
                continue
            if last==candle or not a["side"]:
                processed[symbol]=candle
                continue
            chart(d,a,symbol)
            phase="agotamiento comprador" if a["side"]=="SHORT" else "agotamiento vendedor"
            rsi_note="RSI confirma sobrecompra/sobreventa" if a["rsi_confirmed"] else "RSI sin extremo; señal basada en MACD y pérdida de impulso"
            send(symbol.replace("-","/")+" · ALERTA "+a["side"]+" · H4\\nPosible "+phase+".\\nCruce MACD "+a["cross"].lower()+" confirmado al cierre H4.\\nRSI(14): %.1f · %s.\\n\\nNo entrar todavía: esperar confirmación BOS/CHoCH en M5 o M1 para definir entrada, SL y TP.\\nAlerta informativa; no ejecuta operaciones."%(a["rsi"],rsi_note))
            processed[symbol]=candle
        except Exception as e:
            print("ERROR",symbol,repr(e))
    with open(STATE,"w") as f: json.dump({"symbols":processed},f)

if __name__=="__main__": main()
