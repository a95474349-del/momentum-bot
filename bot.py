import os, json, time, asyncio
from collections import deque, defaultdict
import numpy as np
import websockets
import httpx

SYM        = os.getenv("SYMBOL", "btcusdt").lower()
TF         = os.getenv("TIMEFRAME", "5m")
TG_TOKEN   = os.environ["TELEGRAM_TOKEN"]
TG_CHAT    = os.environ["TELEGRAM_CHAT_ID"]
WHALE_USD  = float(os.getenv("WHALE_USD", "250000"))
FLOW_WIN   = int(os.getenv("FLOW_WINDOW_S", "300"))
MIN_SCORE  = float(os.getenv("MIN_SCORE", "4"))
HORIZON    = int(os.getenv("HORIZON_BARS", "6"))
COOLDOWN   = 3
WEIGHTS_F  = os.getenv("WEIGHTS_FILE", "weights.json")
URL = f"wss://stream.binance.com:9443/stream?streams={SYM}@kline_{TF}/{SYM}@aggTrade"

candles = deque(maxlen=300)
trades  = deque(maxlen=100_000)
pending = []
state   = {"bars": 0, "last_bar": -99, "sqz_prev": False, "val_prev": 0.0}

try:
    saved = json.load(open(WEIGHTS_F))
except FileNotFoundError:
    saved = {}
weights = defaultdict(lambda: 1.0, saved.get("weights", {}))
stats   = defaultdict(lambda: [0, 0], saved.get("stats", {}))

def save():
    json.dump({"weights": dict(weights), "stats": dict(stats)}, open(WEIGHTS_F, "w"))

async def tg(text):
    async with httpx.AsyncClient(timeout=10) as c:
        await c.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                     json={"chat_id": TG_CHAT, "text": text})

def net_flow(now):
    cutoff, total = now - FLOW_WIN, 0.0
    for ts, usd in reversed(trades):
        if ts < cutoff:
            break
        total += usd
    return total

def analyze():
    if len(candles) < 45:
        return None
    c  = list(candles)
    cl = np.array([x["c"] for x in c]); hi = np.array([x["h"] for x in c])
    lo = np.array([x["l"] for x in c]); vo = np.array([x["v"] for x in c])

    spike = vo[-1] > 2.0 * vo[-20:].mean()

    phh, pll = hi[-21:-1].max(), lo[-21:-1].min()
    brk_up = hi[-1] > phh and cl[-1] > phh
    brk_dn = lo[-1] < pll and cl[-1] < pll

    basis = cl[-20:].mean(); sd = cl[-20:].std()
    tr = np.maximum(hi[1:] - lo[1:], np.maximum(abs(hi[1:] - cl[:-1]), abs(lo[1:] - cl[:-1])))
    kc = 1.5 * tr[-20:].mean()
    sqz_on = 2 * sd < kc
    fired  = state["sqz_prev"] and not sqz_on

    dev_series = []
    for i in range(len(cl) - 20, len(cl)):
        hh = hi[i-19:i+1].max(); ll = lo[i-19:i+1].min()
        dev_series.append(cl[i] - ((hh + ll) / 2 + cl[i-19:i+1].mean()) / 2)
    slope, icpt = np.polyfit(np.arange(20), np.array(dev_series), 1)
    val = slope * 19 + icpt
    accel = val - state["val_prev"]

    flow = net_flow(time.time())
    comps = [("momentum", 1 if val > 0 else -1, 1)]
    if accel != 0:
        comps.append(("accel", 1 if accel > 0 else -1, 1))
    if spike:
        comps.append(("vol_spike", 1 if cl[-1] >= cl[-2] else -1, 2))
    if brk_up:
        comps.append(("breakout", 1, 2))
    if brk_dn:
        comps.append(("breakdown", -1, 2))
    if fired:
        comps.append(("squeeze_fire", 1 if val > 0 else -1, 2))
    if abs(flow) > WHALE_USD:
        comps.append(("whale_flow", 1 if flow > 0 else -1, 3))

    return {"comps": comps, "price": cl[-1], "val": val, "flow": flow,
            "sqz_on": sqz_on}

async def on_close():
    state["bars"] += 1
    res = analyze()
    if res is None:
        return
    price, bars = res["price"], state["bars"]

    # 1) APRENDER: evaluar señales antiguas y ajustar pesos
    for sig in pending[:]:
        if bars - sig["bar"] >= HORIZON:
            hit = (price - sig["price"]) * sig["dir"] > 0
            for name in sig["names"]:
                stats[name][0] += int(hit)
                stats[name][1] += 1
                h, t = stats[name]
                rate = (h + 1) / (t + 2)
                weights[name] = min(1.6, max(0.4, rate / 0.5))
            pending.remove(sig)
    save()

    # 2) EMITIR: score ponderado por aciertos pasados
    comps = res["comps"]
    score = sum(d * p * weights[name] for name, d, p in comps)
    if abs(score) >= MIN_SCORE and bars - state["last_bar"] >= COOLDOWN:
        direction = 1 if score > 0 else -1
        names = [n for n, _, _ in comps]
        await tg(
            f"{'🟢 ALCISTA' if direction > 0 else '🔴 BAJISTA'} {SYM.upper()} {TF}\n"
            f"Score: {score:.1f}\nPrecio: {price}\n"
            f"Momentum: {res['val']:.4f}\n"
            f"Flujo neto {FLOW_WIN}s: ${res['flow']:,.0f}\n"
            f"Componentes: {', '.join(names)}"
        )
        pending.append({"bar": bars, "price": price, "dir": direction, "names": names})
        state["last_bar"] = bars

    state["sqz_prev"] = res["sqz_on"]
    state["val_prev"] = res["val"]

async def stream():
    while True:
        try:
            async with websockets.connect(URL, ping_interval=20) as ws:
                await tg(f"✅ Bot iniciado: {SYM.upper()} {TF}")
                async for raw in ws:
                    msg = json.loads(raw)
                    s, d = msg["stream"], msg["data"]
                    if s.endswith("aggTrade"):
                        usd = float(d["p"]) * float(d["q"])
                        trades.append((d["T"] / 1000, -usd if d["m"] else usd))
                    elif "kline" in s and d["k"]["x"]:
                        k = d["k"]
                        candles.append({"o": float(k["o"]), "h": float(k["h"]),
                                        "l": float(k["l"]), "c": float(k["c"]),
                                        "v": float(k["q"])})
                        await on_close()
        except Exception as e:
            print("reconectando:", e)
            await asyncio.sleep(5)

if __name__ == "__main__":
    asyncio.run(stream())
