"""시장 레이더 신호 백테스트 (매주 자동 실행, 정보 전용).

fetch_market.py 의 analyze() 를 그대로 써서, 과거 각 봉에서 신호가 '처음' 뜬 때
다음 봉 시가에 샀다고 보고 N봉 뒤 종가 수익을 모은다. 왕복 비용 0.3% 차감.
결과: docs/data/backtest.json (시장 레이더 화면의 '과거 검증' 표와 알림 문구에 쓰임)
"""
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_market as fm  # noqa: E402

OUT = fm.ROOT / "docs" / "data" / "backtest.json"
COST = 0.003
WARMUP = 120
WINDOW = 200  # 실시간 레이더도 봉 200개로 계산함
COINS = ["BTC", "ETH", "SOL", "XRP", "TRX", "TAO", "ENA", "PEPE", "ZEC", "DOGE", "NEAR", "LTC", "WLD", "BNB",
         "ADA", "AVAX", "LINK", "DOT", "BCH", "UNI", "AAVE", "ATOM", "FIL", "ARB", "OP", "APT", "SUI", "INJ",
         "SEI", "ETC"]
SPLIT = datetime(2023, 1, 1, tzinfo=timezone.utc).timestamp() * 1000


def binance_hist(sym, tf, pages):
    out, end = [], None
    for _ in range(pages):
        p = {"symbol": sym + "USDT", "interval": tf, "limit": 1000}
        if end:
            p["endTime"] = end
        try:
            d = fm.get(f"{fm.BINANCE}/klines", p)
        except Exception as e:  # noqa: BLE001
            print(sym, tf, "실패:", e)
            break
        if not d:
            break
        out = [{"t": int(r[0]), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "v": float(r[7])}
               for r in d] + out
        end = d[0][0] - 1
        if len(d) < 1000:
            break
        time.sleep(0.2)
    return out


def naver_hist(code):
    body = fm.get("https://fchart.stock.naver.com/sise.nhn",
                  {"symbol": code, "timeframe": "day", "count": 2500, "requestType": 0}, raw=True)
    txt = body.decode("euc-kr", "ignore")
    import re
    out = []
    for m in re.finditer(r'data="(\d{8})\|([\d.]+)\|([\d.]+)\|([\d.]+)\|([\d.]+)\|(\d+)"', txt):
        t = int(datetime.strptime(m.group(1), "%Y%m%d").replace(tzinfo=fm.KST).timestamp() * 1000)
        o, h, l, c, v = (float(m.group(i)) for i in range(2, 7))
        if c > 0 and o > 0:
            out.append({"t": t, "o": o, "h": h, "l": l, "c": c, "v": v})
    return out


def btc_regime_map(btc):
    """일(UTC 날짜) → BTC 종가가 200일 평균 위인지."""
    m, s = {}, 0.0
    closes = [x["c"] for x in btc]
    for i, x in enumerate(btc):
        if i >= 200:
            m[x["t"] // 86_400_000] = x["c"] > sum(closes[i - 200:i]) / 200
    return m


def run(c, hs, regime=None):
    """c: 오래된 순 봉. 신호가 처음 뜬 봉마다 이벤트 기록."""
    ev, base, prev = [], {h: [] for h in hs}, set()
    mh = max(hs)
    for i in range(WARMUP, len(c) - 1):
        a = fm.analyze(c[max(0, i - WINDOW + 1):i + 1])
        sig = set(a["signals"]) if a else set()
        entry = c[i + 1]["o"]
        if entry <= 0:
            prev = sig
            continue
        for h in hs:
            if i + h < len(c):
                base[h].append(c[i + h]["c"] / entry - 1)
        if i + mh < len(c):
            reg = regime.get(c[i]["t"] // 86_400_000) if regime is not None else None
            for s in sig - prev:
                ev.append({"sig": s, "t": c[i]["t"], "reg": reg,
                           "r": {h: c[i + h]["c"] / entry - 1 - COST for h in hs}})
        prev = sig
    return ev, base


def summ(xs):
    if not xs:
        return None
    return {"n": len(xs), "win": round(sum(1 for x in xs if x > 0) / len(xs) * 100),
            "med": round(statistics.median(xs) * 100, 1), "mean": round(statistics.fmean(xs) * 100, 1)}


def table(ev, base, hs, labels):
    h1, h2 = hs[1], hs[2]
    out = {"cols": labels, "base": {"w7": summ(base[h1])["win"], "m7": summ(base[h1])["med"],
                    "w30": summ(base[h2])["win"], "m30": summ(base[h2])["med"]}, "items": {}}
    for s in sorted({e["sig"] for e in ev}):
        e = [x for x in ev if x["sig"] == s]
        if len(e) < 20:
            continue
        a, b = summ([x["r"][h1] for x in e]), summ([x["r"][h2] for x in e])
        row = {"n": len(e), "w7": a["win"], "m7": a["med"], "w30": b["win"], "m30": b["med"]}
        # 기간을 나눠도 버티는지 (과최적화 점검)
        early = summ([x["r"][h1] for x in e if x["t"] < SPLIT])
        late = summ([x["r"][h1] for x in e if x["t"] >= SPLIT])
        row["split"] = f"{labels[0]} 승률 ~2022 {early['win'] if early else '-'}% · 2023~ {late['win'] if late else '-'}%"
        dn = [x for x in e if x["reg"] is False]
        if len(dn) >= 20:
            d = summ([x["r"][h2] for x in dn])
            row["down"] = f"BTC 하락장 {labels[1]} 승률 {d['win']}%, 중간 {d['med']:+}% ({d['n']}건)"
        out["items"][s] = row
    return out


def main():
    t0 = time.time()
    res = {"updated": datetime.now(fm.KST).strftime("%Y-%m-%d %H:%M"), "cost": COST}
    btc = binance_hist("BTC", "1d", 3)
    reg = btc_regime_map(btc)

    ev, base = [], {3: [], 7: [], 30: []}
    n = 0
    for s in COINS:
        c = btc if s == "BTC" else binance_hist(s, "1d", 3)
        if len(c) < 300:
            continue
        e, b = run(c, [3, 7, 30], reg)
        ev += e
        for h in b:
            base[h] += b[h]
        n += 1
    res["coins1d"] = table(ev, base, [3, 7, 30], ["7일", "30일"])
    res["coins1d"]["note"] = f"코인 {n}개(바이낸스) 일봉 최대 {len(btc)}일. 신호가 처음 뜬 다음 봉 시가에 사서 7·30일 뒤 종가에 판 결과, 비용 0.3% 차감, 수익은 중간값(%)."
    print("코인 일봉", n, "개", round(time.time() - t0), "초")

    ev, base = [], {6: [], 18: [], 42: []}
    n = 0
    for s in COINS:
        c = binance_hist(s, "4h", 3)
        if len(c) < 500:
            continue
        e, b = run(c, [6, 18, 42], reg)
        ev += e
        for h in b:
            base[h] += b[h]
        n += 1
    res["coins4h"] = table(ev, base, [6, 18, 42], ["3일", "7일"])
    res["coins4h"]["note"] = f"코인 {n}개 4시간봉 최대 3,000봉. 3일(18봉)·7일(42봉) 뒤 결과."
    print("코인 4시간봉", n, "개", round(time.time() - t0), "초")

    ev, base = [], {3: [], 7: [], 30: []}
    n = 0
    for st in fm.CFG["stocks"]:
        code = st["code"].split(".")[0]
        try:
            c = naver_hist(code)
        except Exception as e:  # noqa: BLE001
            print(st["name"], "실패:", e)
            continue
        if len(c) < 300:
            continue
        e, b = run(c, [3, 7, 30], None)
        ev += e
        for h in b:
            base[h] += b[h]
        n += 1
        time.sleep(0.2)
    if n:
        res["stocks1d"] = table(ev, base, [3, 7, 30], ["7일", "30일"])
        res["stocks1d"]["note"] = f"코스피 대형주 {n}개(네이버) 일봉 최대 약 10년. 7·30거래일 뒤 결과, 비용 0.3% 차감."
    print("주식", n, "개", round(time.time() - t0), "초")

    text = json.dumps(res, ensure_ascii=False, indent=1)
    print(text)
    if "--dry" not in sys.argv:
        OUT.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
