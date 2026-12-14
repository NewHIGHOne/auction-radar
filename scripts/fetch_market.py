"""시장 레이더 데이터 수집 (정보 전용 — 주문 기능 없음, 인증키 불필요).

코인: 비트겟 공개 시세 (막히면 바이낸스 공개 시세 데이터로 대체)
주식: 네이버 금융 차트 (막히면 야후 파이낸스로 대체)
결과: docs/data/market.json
"""
import io
import json
import os
import re
import zipfile
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "market.json"
CFG = json.loads((ROOT / "market_config.json").read_text(encoding="utf-8"))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
KST = timezone(timedelta(hours=9))


def get(url, params=None, timeout=20, raw=False, tries=3):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
            return body if raw else json.loads(body)
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url[:90]} → {last}")


# ───────────── 지표 계산 ─────────────

def sma(xs, n):
    return sum(xs[-n:]) / n if len(xs) >= n else None


def rsi(closes, n=14):
    if len(closes) <= n:
        return None
    gains, losses = [], []
    for a, b in zip(closes[:-1], closes[1:]):
        d = b - a
        gains.append(max(d, 0))
        losses.append(max(-d, 0))
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    for g, l in zip(gains[n:], losses[n:]):
        ag = (ag * (n - 1) + g) / n
        al = (al * (n - 1) + l) / n
    if al == 0:
        return 100.0
    return 100 - 100 / (1 + ag / al)


def fractals(highs, lows):
    """윌리엄스 프랙탈(5봉): 가운데 봉이 양옆 2개씩보다 높으면 저항, 낮으면 지지."""
    up = dn = None
    for i in range(len(highs) - 3, 1, -1):
        h = highs[i]
        if up is None and h > max(highs[i - 2:i]) and h >= max(highs[i + 1:i + 3]):
            up = (i, h)
        l = lows[i]
        if dn is None and l < min(lows[i - 2:i]) and l <= min(lows[i + 1:i + 3]):
            dn = (i, l)
        if up and dn:
            break
    return up, dn


FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1]


def analyze(c):
    """c: [{t,o,h,l,c,v}] 오래된 순."""
    if len(c) < 30:
        return None
    closes = [x["c"] for x in c]
    highs = [x["h"] for x in c]
    lows = [x["l"] for x in c]
    vols = [x["v"] for x in c]
    price = closes[-1]

    # 피보나치: 최근 90봉 스윙 고점·저점
    win = c[-90:]
    hi_i = max(range(len(win)), key=lambda i: win[i]["h"])
    lo_i = min(range(len(win)), key=lambda i: win[i]["l"])
    hi, lo = win[hi_i]["h"], win[lo_i]["l"]
    rng = hi - lo or 1e-12
    up_swing = lo_i < hi_i  # 저점 → 고점 (상승 후 되돌림)
    if up_swing:
        retr = (hi - price) / rng  # 0 = 고점, 1 = 저점
        levels = [{"r": r, "p": hi - rng * r} for r in FIB]
    else:
        retr = (price - lo) / rng  # 하락 후 반등: 0 = 저점, 1 = 고점
        levels = [{"r": r, "p": lo + rng * r} for r in FIB]
    if up_swing:
        if retr < 0.236:
            zone = "고점 부근"
        elif retr < 0.382:
            zone = "얕은 눌림 (0.236~0.382)"
        elif retr < 0.5:
            zone = "눌림 (0.382~0.5)"
        elif retr <= 0.618:
            zone = "골든존 (0.5~0.618)"
        elif retr <= 0.786:
            zone = "깊은 눌림 (0.618~0.786)"
        else:
            zone = "저점 부근 (추세 훼손 주의)"
    else:
        if retr < 0.236:
            zone = "하락 후 바닥권"
        elif retr < 0.382:
            zone = "약한 반등"
        elif retr < 0.618:
            zone = "반등 중 (0.382~0.618 저항대)"
        else:
            zone = "강한 반등 (0.618 위)"

    up, dn = fractals(highs, lows)
    res = up[1] if up else None
    sup = dn[1] if dn else None
    prev = closes[-2]

    vavg = sum(vols[-21:-1]) / 20 if len(vols) >= 21 else None
    vratio = (vols[-1] / vavg) if vavg else None
    # 진행 중인 봉은 거래량이 덜 찼을 수 있어 직전 완성봉도 같이 봄
    vratio_prev = (vols[-2] / (sum(vols[-22:-2]) / 20)) if len(vols) >= 22 and sum(vols[-22:-2]) else None
    vmax = max(v for v in (vratio, vratio_prev) if v is not None) if (vratio or vratio_prev) else None

    r14 = rsi(closes)
    m20, m60 = sma(closes, 20), sma(closes, 60)
    if m20 and m60:
        trend = "상승" if price > m20 > m60 else "하락" if price < m20 < m60 else "횡보"
    else:
        trend = "-"

    sig, score = [], 0
    if up_swing and 0.5 <= retr <= 0.618:
        sig.append("골든존"); score += 2
    if vmax and vmax >= 2:
        sig.append("거래량 급증"); score += 2
    if res and price > res and prev <= res:
        sig.append("프랙탈 돌파"); score += 2
    elif res and price > res:
        sig.append("저항 위"); score += 1
    if sup and price < sup:
        sig.append("지지 이탈"); score -= 2
    if r14 is not None and r14 <= 30:
        sig.append("과매도"); score += 1
    if r14 is not None and r14 >= 75:
        sig.append("과열"); score -= 1
    if trend == "상승":
        score += 1
    # 골든존 + 거래량 + 지지 위 = 전략 조합 충족
    if "골든존" in sig and "거래량 급증" in sig and (sup is None or price >= sup):
        sig.insert(0, "전략 조합"); score += 2

    def chg(n):
        return (price / closes[-1 - n] - 1) * 100 if len(closes) > n and closes[-1 - n] else None

    return {
        "price": price,
        "chg1": chg(1), "chg7": chg(7), "chg30": chg(30),
        "rsi": r14, "trend": trend,
        "vol": vmax,
        "fib": {"hi": hi, "lo": lo, "up": up_swing, "pos": retr, "zone": zone, "levels": levels},
        "frac": {
            "res": res, "sup": sup,
            "dRes": (res / price - 1) * 100 if res else None,
            "dSup": (price / sup - 1) * 100 if sup else None,
        },
        "signals": sig, "score": score,
        "spark": closes[-60:],
        "last": c[-1]["t"],
    }


# ───────────── 코인 ─────────────

def bitget_universe():
    # areaSymbol=yes 는 토큰화 주식(rGOOG 등) 같은 별도 구역 상품 → 진짜 코인만 남김
    sym = get("https://api.bitget.com/api/v2/spot/public/symbols")["data"]
    ok = {x["symbol"] for x in sym if x.get("areaSymbol") == "no" and x.get("status") == "online" and x.get("quoteCoin") == "USDT"}
    d = get("https://api.bitget.com/api/v2/spot/market/tickers")["data"]
    rows = []
    for x in d:
        s = x.get("symbol", "")
        if s not in ok:
            continue
        rows.append((s[:-4], float(x.get("usdtVolume") or x.get("quoteVolume") or 0)))
    return rows


def bitget_candles(base, tf):
    g = {"1d": "1day", "4h": "4h"}[tf]
    d = get("https://api.bitget.com/api/v2/spot/market/candles",
            {"symbol": base + "USDT", "granularity": g, "limit": 200})["data"]
    out = [{"t": int(r[0]), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "v": float(r[6] or r[5])} for r in d]
    return sorted(out, key=lambda x: x["t"])


def bitget_funding():
    try:
        d = get("https://api.bitget.com/api/v2/mix/market/tickers", {"productType": "USDT-FUTURES"})["data"]
        return {x["symbol"][:-4]: float(x["fundingRate"]) * 100 for x in d if x.get("fundingRate") not in (None, "")}
    except Exception as e:  # noqa: BLE001
        print("펀딩비 실패:", e)
        return {}


BINANCE = "https://data-api.binance.vision/api/v3"


def binance_universe():
    d = get(f"{BINANCE}/ticker/24hr")
    return [(x["symbol"][:-4], float(x["quoteVolume"])) for x in d if x["symbol"].endswith("USDT")]


def binance_candles(base, tf):
    d = get(f"{BINANCE}/klines", {"symbol": base + "USDT", "interval": tf, "limit": 200})
    return [{"t": int(r[0]), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "v": float(r[7])} for r in d]


def coins():
    src = "비트겟"
    try:
        uni = bitget_universe()
        candles = bitget_candles
        bitget_candles("BTC", "1d")  # 실제로 차트도 되는지 확인
    except Exception as e:  # noqa: BLE001
        print("비트겟 실패 → 바이낸스 공개 데이터로 대체:", e)
        src = "바이낸스(대체)"
        uni = binance_universe()
        candles = binance_candles
    excl = set(CFG["coinExclude"])
    uni = [(b, v) for b, v in uni if b not in excl and not re.search(r"(UP|DOWN|BULL|BEAR|[235]L|[235]S)$", b)]
    uni.sort(key=lambda x: -x[1])
    vol = dict(uni)
    pick = list(CFG["coinAlways"])
    for b, _ in uni:
        if len(pick) >= CFG["coinTop"]:
            break
        if b not in pick:
            pick.append(b)
    fund = bitget_funding() if src == "비트겟" else {}
    items = []
    for b in pick:
        row = {"sym": b, "name": b, "qv": vol.get(b), "funding": fund.get(b), "tf": {}}
        for tf in ("1d", "4h"):
            try:
                a = analyze(candles(b, tf))
                if a:
                    row["tf"][tf] = a
            except Exception as e:  # noqa: BLE001
                print(b, tf, "실패:", e)
            time.sleep(0.12)
        if row["tf"]:
            items.append(row)
    print(f"코인 {len(items)}개 ({src})")
    return {"source": src, "items": items}


# ───────────── 주식 ─────────────

def naver_candles(code):
    body = get("https://fchart.stock.naver.com/sise.nhn",
               {"symbol": code, "timeframe": "day", "count": 200, "requestType": 0}, raw=True)
    txt = body.decode("euc-kr", "ignore")
    out = []
    for m in re.finditer(r'data="(\d{8})\|([\d.]+)\|([\d.]+)\|([\d.]+)\|([\d.]+)\|(\d+)"', txt):
        t = int(datetime.strptime(m.group(1), "%Y%m%d").replace(tzinfo=KST).timestamp() * 1000)
        o, h, l, c, v = (float(m.group(i)) for i in range(2, 7))
        if c > 0:
            out.append({"t": t, "o": o, "h": h, "l": l, "c": c, "v": v})
    if len(out) < 30:
        raise RuntimeError("네이버 데이터 부족")
    return out


def yahoo_candles(code):
    d = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}", {"range": "1y", "interval": "1d"})
    r = d["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(r["timestamp"]):
        if None in (q["open"][i], q["high"][i], q["low"][i], q["close"][i]):
            continue
        out.append({"t": t * 1000, "o": q["open"][i], "h": q["high"][i], "l": q["low"][i], "c": q["close"][i], "v": q["volume"][i] or 0})
    return out


# ───────────── 공시 (오픈다트) ─────────────

DART_KEY = os.environ.get("DART_API_KEY", "").strip()
DART_HOT = ["유상증자", "무상증자", "자기주식", "자사주", "최대주주", "공급계약", "전환사채", "신주인수권",
            "합병", "분할", "영업정지", "소송", "횡령", "배임", "감자", "상장폐지", "관리종목", "투자주의",
            "잠정실적", "영업(잠정)실적", "현금ㆍ현물배당", "현금배당", "타법인주식", "유형자산"]
DART_BAD = ["유상증자", "전환사채", "신주인수권", "감자", "횡령", "배임", "영업정지", "상장폐지", "관리종목", "소송"]


def dart_corp_codes():
    body = get("https://opendart.fss.or.kr/api/corpCode.xml", {"crtfc_key": DART_KEY}, raw=True, timeout=60)
    xml = zipfile.ZipFile(io.BytesIO(body)).read("CORPCODE.xml").decode("utf-8", "ignore")
    out = {}
    for blk in re.findall(r"<list>(.*?)</list>", xml, re.S):
        cc = re.search(r"<corp_code>(\d+)</corp_code>", blk)
        sc = re.search(r"<stock_code>\s*(\d{6})\s*</stock_code>", blk)
        if cc and sc:
            out[sc.group(1)] = cc.group(1)
    return out


def dart_filings(items):
    if not DART_KEY:
        print("DART_API_KEY 없음 → 공시 건너뜀")
        return
    try:
        codes = dart_corp_codes()
    except Exception as e:  # noqa: BLE001
        print("오픈다트 기업코드 실패:", e)
        return
    end = datetime.now(KST)
    bgn = (end - timedelta(days=30)).strftime("%Y%m%d")
    for it in items:
        cc = codes.get(it["sym"])
        if not cc:
            continue
        try:
            d = get("https://opendart.fss.or.kr/api/list.json",
                    {"crtfc_key": DART_KEY, "corp_code": cc, "bgn_de": bgn, "end_de": end.strftime("%Y%m%d"), "page_count": 15})
        except Exception as e:  # noqa: BLE001
            print(it["name"], "공시 실패:", e)
            continue
        rows = []
        for x in d.get("list", []) or []:
            nm = re.sub(r"\s+", " ", x.get("report_nm", "")).strip()
            hot = any(k in nm for k in DART_HOT)
            bad = any(k in nm for k in DART_BAD)
            rows.append({"d": x.get("rcept_dt", ""), "nm": nm, "no": x.get("rcept_no", ""), "hot": hot, "bad": bad})
        it["filings"] = rows[:10]
        recent = [r for r in rows if r["hot"] and r["d"] >= (end - timedelta(days=7)).strftime("%Y%m%d")]
        if recent:
            a = it["tf"]["1d"]
            if any(r["bad"] for r in recent):
                a["signals"].append("악재성 공시"); a["score"] -= 1
            else:
                a["signals"].append("주요 공시"); a["score"] += 1
        time.sleep(0.15)
    print("공시 붙임:", sum(1 for it in items if it.get("filings")))


def stocks():
    items, srcs = [], set()
    for s in CFG["stocks"]:
        code = s["code"]
        short = code.split(".")[0]
        cand = None
        if short.isdigit():
            try:
                cand = naver_candles(short); srcs.add("네이버 금융")
            except Exception as e:  # noqa: BLE001
                print(code, "네이버 실패:", e)
        if cand is None:
            try:
                cand = yahoo_candles(code); srcs.add("야후 파이낸스")
            except Exception as e:  # noqa: BLE001
                print(code, "야후 실패:", e)
                continue
        a = analyze(cand)
        if a:
            items.append({"sym": short, "code": code, "name": s["name"], "tf": {"1d": a}})
        time.sleep(0.2)
    dart_filings(items)
    print(f"주식 {len(items)}개 ({', '.join(sorted(srcs))})")
    return {"source": " · ".join(sorted(srcs)) or "-", "items": items}


# ───────────── 알림 (골든존 등 새 신호 → 휴대폰 푸시) ─────────────

ALERT_SIGS = CFG.get("alertSignals", ["전략 조합", "골든존"])
ALERT_COOL_H = CFG.get("alertCooldownHours", 24)
TF_NAME = {"1d": "일봉", "4h": "4시간봉"}


def fmt_price(v, krw):
    if v is None:
        return "-"
    if krw:
        return f"{round(v):,}원"
    d = 1 if v >= 1000 else 2 if v >= 100 else 3 if v >= 1 else 5 if v >= 0.01 else 8
    return f"${v:,.{d}f}"


def find_alerts(data, old):
    """이번에 새로 뜬 알림 신호만 고름. 같은 종목·봉·신호는 쿨다운 시간 안에 다시 안 보냄."""
    now = datetime.now(KST)
    log = {k: v for k, v in (old.get("alertLog") or {}).items()
           if now - datetime.fromisoformat(v) < timedelta(hours=ALERT_COOL_H)}
    prev = {}
    for kind in ("coins", "stocks"):
        for it in (old.get(kind) or {}).get("items", []):
            for tf, a in it.get("tf", {}).items():
                prev[f"{kind}|{it['sym']}|{tf}"] = set(a.get("signals", []))
    out = []
    for kind in ("coins", "stocks"):
        krw = kind == "stocks"
        for it in data[kind].get("items", []):
            for tf, a in it.get("tf", {}).items():
                base = f"{kind}|{it['sym']}|{tf}"
                was = prev.get(base, set())
                new = [s for s in ALERT_SIGS if s in a["signals"] and s not in was and f"{base}|{s}" not in log]
                if not new:
                    continue
                # 전략 조합이 뜨면 골든존은 같이 묶어서 한 번만
                top = new[0]
                for s in new:
                    log[f"{base}|{s}"] = now.isoformat(timespec="minutes")
                out.append({
                    "t": now.strftime("%m-%d %H:%M"), "kind": kind, "sym": it["sym"], "name": it["name"],
                    "tf": tf, "sig": top, "price": a["price"],
                    "text": f"{'🟣' if top == '전략 조합' else '🟡'} {it['name']} {TF_NAME.get(tf, tf)} {top}\n"
                            f"가격 {fmt_price(a['price'], krw)} · RSI {a['rsi']:.0f} · {a['fib']['zone']}\n"
                            f"신호: {', '.join(a['signals'])}",
                })
    data["alertLog"] = log
    hist = out + (old.get("alerts") or [])
    data["alerts"] = hist[:40]
    return out


def push(alerts):
    if not alerts:
        print("새 알림 없음")
        return
    topic = os.environ.get("NTFY_TOPIC", "").strip() or CFG.get("ntfyTopic", "")
    tg_tok = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    tg_chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    page = "https://newhighone.github.io/auction-radar/market/"
    # 한 번에 너무 많으면 묶어서 보냄
    chunks = [alerts[i:i + 5] for i in range(0, min(len(alerts), 20), 5)]
    for ch in chunks:
        title = f"시장 레이더 · {ch[0]['name']} {ch[0]['sig']}" + (f" 외 {len(ch) - 1}건" if len(ch) > 1 else "")
        body = "\n\n".join(a["text"] for a in ch)
        if topic:
            try:
                msg = {"topic": topic, "title": title, "message": body, "click": page,
                       "priority": 4 if any(a["sig"] == "전략 조합" for a in ch) else 3,
                       "tags": ["chart_with_upwards_trend"]}
                req = urllib.request.Request("https://ntfy.sh/", data=json.dumps(msg).encode("utf-8"), method="POST",
                                             headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=15).read()
            except Exception as e:  # noqa: BLE001
                print("ntfy 실패:", e)
        if tg_tok and tg_chat:
            try:
                q = urllib.parse.urlencode({"chat_id": tg_chat, "text": title + "\n\n" + body + "\n\n" + page}).encode()
                urllib.request.urlopen(f"https://api.telegram.org/bot{tg_tok}/sendMessage", data=q, timeout=15).read()
            except Exception as e:  # noqa: BLE001
                print("텔레그램 실패:", e)
    print(f"알림 {len(alerts)}건 보냄")


def main():
    old = {}
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            old = {}
    data = {"updated": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
            "ntfyTopic": CFG.get("ntfyTopic", ""), "alertSignals": ALERT_SIGS}
    for key, fn in (("coins", coins), ("stocks", stocks)):
        try:
            res = fn()
            # 이번에 통째로 실패하면 지난 데이터 유지
            data[key] = res if res["items"] else old.get(key, res)
        except Exception as e:  # noqa: BLE001
            print(key, "전체 실패:", e)
            data[key] = old.get(key, {"source": "-", "items": []})
    try:
        alerts = find_alerts(data, old)
    except Exception as e:  # noqa: BLE001
        print("알림 계산 실패:", e)
        alerts = []
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if not data["coins"]["items"] and not data["stocks"]["items"]:
        sys.exit("데이터를 하나도 받지 못했습니다")
    if os.environ.get("TEST_PUSH") == "1":
        push([{"name": "테스트", "sig": "알림 연결 확인", "text": "✅ 시장 레이더 알림이 잘 연결됐습니다.\n골든존·전략 조합이 새로 뜨면 이렇게 옵니다."}])
    push(alerts)


if __name__ == "__main__":
    main()
