"""비트겟 심볼 구분 필드 확인 (1회성)."""
import json, urllib.request
from pathlib import Path
def get(u):
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=30) as r:
        return json.loads(r.read())
out = {}
sym = get("https://api.bitget.com/api/v2/spot/public/symbols")["data"]
out["spot_fields"] = {s["symbol"]: s for s in sym if s["symbol"] in ("BTCUSDT", "RNETUSDT", "RGOOGUSDT", "PEPEUSDT")}
out["spot_keys"] = sorted({k for s in sym for k in s})
for k in out["spot_keys"]:
    vals = {}
    for s in sym:
        v = str(s.get(k))
        if len(vals) < 15: vals[v] = vals.get(v, 0) + 1
        elif v in vals: vals[v] += 1
    out.setdefault("spot_vals", {})[k] = vals if len(vals) < 15 else "many"
fut = get("https://api.bitget.com/api/v2/mix/market/contracts?productType=USDT-FUTURES")["data"]
out["fut_keys"] = sorted({k for s in fut for k in s})
out["fut_sample"] = [s for s in fut if s["symbol"] in ("BTCUSDT", "NVDAUSDT", "TSLAUSDT", "GOOGLUSDT", "RNETUSDT")]
out["fut_symbols"] = sorted(s["symbol"] for s in fut)
try:
    coins = get("https://api.bitget.com/api/v2/spot/public/coins")["data"]
    out["coin_sample"] = [c for c in coins if c.get("coin") in ("BTC", "RNET", "RGOOG")]
except Exception as e:
    out["coin_err"] = str(e)
Path("probe/result3.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
