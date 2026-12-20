"""Independent closed-candle SMC structure logic. No third-party source copied."""
def _pivots(cs, strength):
    highs, lows = [], []
    for i in range(strength, len(cs)-strength):
        w = cs[i-strength:i+strength+1]
        if all(cs[i]["h"] > x["h"] for j,x in enumerate(w) if j != strength):
            highs.append((i, cs[i]["h"]))
        if all(cs[i]["l"] < x["l"] for j,x in enumerate(w) if j != strength):
            lows.append((i, cs[i]["l"]))
    return highs, lows

def _event(kind, direction, i, level, candle):
    return {"type":kind,"direction":direction,"index":i,"time":candle["t"],
            "level":float(level),"close":float(candle["c"])}

def _structure(cs, strength, prefix):
    ph, pl = _pivots(cs, strength)
    ih = il = 0
    last_h = last_l = None
    crossed_h = crossed_l = None
    bias = 0
    events, sweeps = [], []
    pending = None
    ttl = max(6, strength*4)
    for i,c in enumerate(cs):
        while ih < len(ph) and ph[ih][0]+strength < i:
            last_h = ph[ih]; ih += 1
        while il < len(pl) and pl[il][0]+strength < i:
            last_l = pl[il]; il += 1
        prev = cs[i-1]["c"] if i else c["c"]
        if last_l and c["l"] < last_l[1] and c["c"] > last_l[1]:
            pending={"direction":"ALCISTA","index":i}
            sweeps.append(_event("SWEEP","ALCISTA",i,last_l[1],c))
        elif last_h and c["h"] > last_h[1] and c["c"] < last_h[1]:
            pending={"direction":"BAJISTA","index":i}
            sweeps.append(_event("SWEEP","BAJISTA",i,last_h[1],c))
        if pending and i-pending["index"] > ttl:
            pending=None
        broke_h=bool(last_h and prev <= last_h[1] < c["c"] and crossed_h != last_h[0])
        broke_l=bool(last_l and prev >= last_l[1] > c["c"] and crossed_l != last_l[0])
        if broke_h:
            crossed_h=last_h[0]
            kind="CHoCH" if bias == -1 else "BOS"
            events.append(_event(prefix+"_"+kind,"ALCISTA",i,last_h[1],c)); bias=1
        if broke_l:
            crossed_l=last_l[0]
            kind="CHoCH" if bias == 1 else "BOS"
            events.append(_event(prefix+"_"+kind,"BAJISTA",i,last_l[1],c)); bias=-1
        # Sweep alone is not an entry: require subsequent opposite internal break.
        if pending and i > pending["index"]:
            if pending["direction"]=="ALCISTA" and last_h and prev <= last_h[1] < c["c"]:
                events.append(_event("SWEEP_CHOCH","ALCISTA",i,last_h[1],c)); pending=None
            elif pending["direction"]=="BAJISTA" and last_l and prev >= last_l[1] > c["c"]:
                events.append(_event("SWEEP_CHOCH","BAJISTA",i,last_l[1],c)); pending=None
    return {"bias":bias,"events":events,"sweeps":sweeps,
            "last_high":last_h[1] if last_h else None,
            "last_low":last_l[1] if last_l else None}

def analyze(candles):
    if len(candles)<40:
        raise ValueError("Se necesitan al menos 40 velas cerradas para SMC")
    swing=_structure(candles,3,"SWING")
    internal=_structure(candles,2,"INTERNAL")
    se,ie=swing["events"],internal["events"]
    sweeps=swing["sweeps"]+internal["sweeps"]
    pick=lambda seq,typ: next((e for e in reversed(seq) if e["type"]==typ),None)
    latest_bos=pick(se,"SWING_BOS")
    latest_choch=pick(se,"SWING_CHoCH")
    latest_ibos=pick(ie,"INTERNAL_BOS")
    latest_ichoch=pick(ie,"INTERNAL_CHoCH")
    bias=swing["bias"]
    trend="ALCISTA" if bias==1 else "BAJISTA" if bias==-1 else "LATERAL"
    if trend=="LATERAL":
        hs,ls=_pivots(candles,3)
        if len(hs)>=2 and len(ls)>=2:
            if hs[-1][1]>hs[-2][1] and ls[-1][1]>ls[-2][1]: trend="ALCISTA"
            elif hs[-1][1]<hs[-2][1] and ls[-1][1]<ls[-2][1]: trend="BAJISTA"
    level=swing["last_low"] if trend=="ALCISTA" else (swing["last_high"] if trend=="BAJISTA" else None)
    return {
        "trend":trend,"level":level,"close":float(candles[-1]["c"]),
        "candle_time":int(candles[-1]["t"]),
        "swing_bos":latest_bos,"swing_choch":latest_choch,
        "internal_bos":latest_ibos,"internal_choch":latest_ichoch,
        "liquidity_sweep":sweeps[-1] if sweeps else None,
        "sweep_choch":pick(ie,"SWEEP_CHOCH")
    }
