import os, asyncio
import numpy as np
import httpx

BASE       = "https://api.binance.com"
TG_TOKEN   = os.getenv("TELEGRAM_TOKEN", "")
TG_CHAT    = os.getenv("TELEGRAM_CHAT_ID", "")
TF         = os.getenv("SCAN_TIMEFRAME", "1h")
MIN_VOL    = float(os.getenv("MIN_VOL_USD", "5000000"))   # volumen 24h mínimo en USDT
TOP_N      = int(os.getenv("TOP_N", "10"))
MIN_SCORE  = float(os.getenv("MIN_SCORE", "4"))
EVERY_S    = int(os.getenv("SCAN_EVERY_S", "900"))
CONCURRENCY = 3
PAUSE_S    = 0.15   # respeta el límite de peso de Binance

EXCL_SUFFIX = ("UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT")   # tokens apalancados
EXCL_BASE   = {"USDC", "FDUSD", "TUSD", "BUSD", "DAI", "USDP", "EUR", "AEUR"}  # stablecoins

def analyze(a):
    """a: array (n, 5) con columnas open, high, low, close, quote_volume (velas cerradas)."""
    if len(a) < 60:
        return None
    o, h, l, c, v = a.T

    vol_ratio = v[-1] / v[-21:-1].mean()
    spike = vol_ratio > 2.0

    phh, pll = h[-21:-1].max(), l[-21:-1].min()
    brk_up = h[-1] > phh and c[-1] > phh
    brk_dn = l[-1] < pll and c[-1] < pll

    def squeeze(end):
        cl, hi, lo = c[:end + 1], h[:end + 1], l[:end + 1]
        sd = cl[-20:].std()
        tr = np.maximum(hi[1:] - lo[1:], np.maximum(abs(hi[1:] - cl[:-1]), abs(lo[1:] - cl[:-1])))
        return 2 * sd < 1.5 * tr[-20:].mean()

    sq_now = squeeze(len(c) - 1)
    sq_prev = squeeze(len(c) - 2)
    fired = sq_prev and not sq_now

    devs = []
    for i in range(len(c) - 20, len(c)):
        hh, ll = h[i - 19:i + 1].max(), l[i - 19:i + 1].min()
        devs.append(c[i] - ((hh + ll) / 2 + c[i - 19:i + 1].mean()) / 2)
    slope, icpt = np.polyfit(np.arange(20), np.array(devs), 1)
    val = slope * 19 + icpt

    comps = [("momentum", 1 if val > 0 else -1, 1),
             ("trend", 1 if slope > 0 else -1, 1)]
    if spike:
        comps.append(("vol_spike", 1 if c[-1] >= o[-1] else -1, 2))
    if brk_up:
        comps.append(("breakout", 1, 2))
    if brk_dn:
        comps.append(("breakdown", -1, 2))
    if fired:
        comps.append(("squeeze_fire", 1 if val > 0 else -1, 2))

    score = sum(d * p for _, d, p in comps)
    return {"score": score, "price": c[-1], "vol_ratio": vol_ratio,
            "chg24": (c[-1] / c[-25] - 1) * 100 if len(c) > 25 else 0.0,
            "names": [n for n, _, _ in comps]}

async def universe(client):
    r = await client.get(f"{BASE}/api/v3/ticker/24hr", timeout=15)
    r.raise_for_status()
    out = []
    for t in r.json():
        s = t["symbol"]
        if not s.endswith("USDT") or s.endswith(EXCL_SUFFIX):
            continue
        if s[:-4] in EXCL_BASE or float(t["quoteVolume"]) < MIN_VOL:
            continue
        out.append(s)
    return out

async def scan_one(client, sem, sym):
    async with sem:
        try:
            r = await client.get(f"{BASE}/api/v3/klines",
                                 params={"symbol": sym, "interval": TF, "limit": 100},
                                 timeout=10)
            r.raise_for_status()
            rows = r.json()[:-1]   # descarta la vela aún abierta
            arr = np.array([[float(x[1]), float(x[2]), float(x[3]), float(x[4]), float(x[7])]
                            for x in rows])
            await asyncio.sleep(PAUSE_S)
            res = analyze(arr)
            return (sym, res) if res else None
        except Exception as e:
            print(f"error {sym}: {e}")
            return None

async def tg(text):
    if not TG_TOKEN:
        return
    async with httpx.AsyncClient(timeout=10) as c:
        await c.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                     json={"chat_id": TG_CHAT, "text": text})

async def run_once():
    async with httpx.AsyncClient() as client:
        syms = await universe(client)
        print(f"Escaneando {len(syms)} pares {TF}...")
        sem = asyncio.Semaphore(CONCURRENCY)
        results = await asyncio.gather(*(scan_one(client, sem, s) for s in syms))

    ranked = sorted([r for r in results if r], key=lambda x: abs(x[1]["score"]), reverse=True)
    picks = [(s, r) for s, r in ranked if abs(r["score"]) >= MIN_SCORE][:TOP_N]

    if not picks:
        print("Sin señales fuertes en este escaneo.")
        return
    lines = [f"🔎 Scanner {TF} · {len(syms)} pares analizados"]
    for s, r in picks:
        lines.append(
            f"{'🟢' if r['score'] > 0 else '🔴'} {s} score {r['score']:+.0f} · "
            f"precio {r['price']:g} · vol x{r['vol_ratio']:.1f} · 24h {r['chg24']:+.1f}%\n"
            f"   {', '.join(r['names'])}")
    msg = "\n".join(lines)
    print(msg)
    await tg(msg[:4000])

async def main():
    while True:
        try:
            await run_once()
        except Exception as e:
            print("error en escaneo:", e)
        await asyncio.sleep(EVERY_S)

if __name__ == "__main__":
    asyncio.run(main())
