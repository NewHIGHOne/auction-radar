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


def atr(c, n=14):
    """평균 실제 변동폭(ATR): 손절 참고선 계산용."""
    if len(c) <= n:
        return None
    tr = [max(b["h"] - b["l"], abs(b["h"] - a["c"]), abs(b["l"] - a["c"])) for a, b in zip(c[:-1], c[1:])]
    return sum(tr[-n:]) / n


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

    # ── 거래량 + 방향: 거래량이 터진 봉이 오르며 터졌나, 내리며 터졌나 ──
    vdir = None
    if vmax and vmax >= 2:
        k = -1 if (vratio or 0) >= 2 else -2  # 거래량이 터진 봉 (지금 봉 또는 직전 완성봉)
        b, pc = c[k], closes[k - 1]
        rng_b = (b["h"] - b["l"]) or 1e-12
        upper = (b["h"] - max(b["o"], b["c"])) / rng_b  # 윗꼬리 비율
        close_pos = (b["c"] - b["l"]) / rng_b            # 종가가 봉 안에서 어디쯤 (0=저가, 1=고가)
        base_i = len(c) + k - 20
        runup = (b["h"] / closes[base_i] - 1) if base_i >= 0 and closes[base_i] else 0
        if runup >= 0.15 and (upper >= 0.5 or close_pos <= 0.35):
            # 많이 오른 뒤 거래량은 터졌는데 못 올라가고 밀림 → 큰손이 넘기는 중일 수 있음
            vdir = "분산 경고"; sig.append("분산 경고"); score -= 2
        elif b["c"] > b["o"] and b["c"] >= pc:
            vdir = "매수 폭발"; sig.append("매수 폭발"); score += 2
        elif b["c"] < b["o"] and b["c"] < pc:
            vdir = "투매"; sig.append("투매"); score -= 2
        else:
            vdir = "거래량 급증"; sig.append("거래량 급증"); score += 1

    # ── 조용한 매집: 가격은 옆으로, 거래량만 꾸준히 늘어남 ──
    accum = None
    if len(c) >= 60:
        p20 = closes[-21]
        hi20, lo20 = max(highs[-20:]), min(lows[-20:])
        flat = p20 and abs(price / p20 - 1) <= 0.05 and (hi20 - lo20) / price <= 0.15
        v_now, v_before = sum(vols[-20:]) / 20, sum(vols[-60:-20]) / 40
        v_a, v_b = sum(vols[-10:]) / 10, sum(vols[-20:-10]) / 10
        if v_before:
            accum = v_now / v_before
        if flat and v_before and v_now >= 1.4 * v_before and v_a >= v_b and vdir not in ("투매", "분산 경고"):
            sig.append("매집 의심"); score += 1
    if res and price > res and prev <= res:
        sig.append("프랙탈 돌파"); score += 2
    elif res and price > res:
        sig.append("저항 위"); score += 1
    if sup and price < sup:
        sig.append("지지 이탈"); score -= 2
    if r14 is not None and r14 <= 30:
        sig.append("과매도"); score += 1
    if r14 is not None and r14 >= 75:
        # 백테스트: 코인 일봉에서만 추세가 이어진 경우가 많았음(30일 승률 56%) → 가점은 coins()에서 일봉에만.
        # 코인 4시간봉(7일 승률 40%)·주식(47%)에선 효과 없어 점수 0
        sig.append("강세 지속")
    if trend == "상승":
        score += 1
    # 골든존 + 오르면서 터진 거래량 + 지지 위 = 전략 조합 충족
    if "골든존" in sig and "매수 폭발" in sig and (sup is None or price >= sup):
        sig.insert(0, "전략 조합"); score += 2

    def chg(n):
        return (price / closes[-1 - n] - 1) * 100 if len(closes) > n and closes[-1 - n] else None

    return {
        "price": price,
        "chg1": chg(1), "chg7": chg(7), "chg30": chg(30),
        "rsi": r14, "trend": trend,
        "atr": atr(c), "ma200": sma(closes, 200),
        "vol": vmax, "vdir": vdir, "accum": accum,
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


def bitget_futures():
    """선물 펀딩비(%)와 미결제약정(OI, 선물에 걸린 코인 수량)."""
    try:
        d = get("https://api.bitget.com/api/v2/mix/market/tickers", {"productType": "USDT-FUTURES"})["data"]
    except Exception as e:  # noqa: BLE001
        print("선물 데이터 실패:", e)
        return {}, {}
    fund, oi = {}, {}
    for x in d:
        b = x.get("symbol", "")[:-4]
        try:
            if x.get("fundingRate") not in (None, ""):
                fund[b] = float(x["fundingRate"]) * 100
            if x.get("holdingAmount") not in (None, ""):
                oi[b] = float(x["holdingAmount"])
        except ValueError:
            pass
    return fund, oi


FUND_HOT = 0.05    # % (8시간마다) 이 이상이면 롱 과열
FUND_COLD = -0.03  # % 이 이하면 숏 과열
OI_JUMP = 15       # % 24시간 미결제약정 증가


def oi_change(hist, now_ms, hours):
    """hist: [[ms, oi], ...] 에서 약 hours 시간 전 값 대비 변화율(%)."""
    if not hist:
        return None
    target = now_ms - hours * 3600_000
    past = [h for h in hist if h[0] <= target + 1800_000]
    if not past:
        return None
    t0, v0 = past[-1]
    age = now_ms - t0
    if age < hours * 3600_000 * 0.6 or age > hours * 3600_000 * 1.25 + 3600_000 or not v0:
        return None
    return (hist[-1][1] / v0 - 1) * 100


def futures_signals(row, oi_hist):
    """펀딩비·미결제약정을 점수와 신호에 반영 (모든 봉에 같이)."""
    f = row.get("funding")
    o24 = row.get("oi24")
    for a in row["tf"].values():
        if f is not None and f >= FUND_HOT:
            a["signals"].append("롱 과열"); a["score"] -= 1
        elif f is not None and f <= FUND_COLD:
            a["signals"].append("숏 과열"); a["score"] += 1
        if o24 is not None and o24 >= OI_JUMP:
            a["signals"].append("미결제 급증")


BINANCE = "https://data-api.binance.vision/api/v3"


def binance_universe():
    d = get(f"{BINANCE}/ticker/24hr")
    return [(x["symbol"][:-4], float(x["quoteVolume"])) for x in d if x["symbol"].endswith("USDT")]


def binance_candles(base, tf):
    d = get(f"{BINANCE}/klines", {"symbol": base + "USDT", "interval": tf, "limit": 200})
    return [{"t": int(r[0]), "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "v": float(r[7])} for r in d]


def coins(old=None):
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
    fund, oi = bitget_futures() if src == "비트겟" else ({}, {})
    now_ms = int(time.time() * 1000)
    oi_hist = {k: [h for h in v if now_ms - h[0] <= 30 * 3600_000]
               for k, v in ((old or {}).get("oiHist") or {}).items()}
    for b, v in oi.items():
        if b in pick:
            oi_hist.setdefault(b, []).append([now_ms, v])
    oi_hist = {k: v for k, v in oi_hist.items() if k in pick}
    items = []
    for b in pick:
        hist = oi_hist.get(b, [])
        row = {"sym": b, "name": b, "qv": vol.get(b), "funding": fund.get(b), "tf": {},
               "oi": oi.get(b), "oi4": oi_change(hist, now_ms, 4), "oi24": oi_change(hist, now_ms, 24)}
        for tf in ("1d", "4h"):
            try:
                a = analyze(candles(b, tf))
                if a:
                    if tf == "1d" and "강세 지속" in a["signals"]:
                        a["score"] += 1
                    row["tf"][tf] = a
            except Exception as e:  # noqa: BLE001
                print(b, tf, "실패:", e)
            time.sleep(0.12)
        if row["tf"]:
            futures_signals(row, oi_hist)
            items.append(row)
    btc_up = btc_regime(items)
    print(f"코인 {len(items)}개 ({src}) · BTC {'상승장' if btc_up else '하락장' if btc_up is False else '판단 불가'}")
    return {"source": src, "items": items, "oiHist": oi_hist, "btcUp": btc_up}


def btc_regime(items):
    """BTC 일봉 종가가 200일 이동평균 위면 상승장. 하락장에서는 골든존·전략 조합 승률이 크게 낮아서(백테스트) 점수를 되돌리고 표시함."""
    btc = next((it for it in items if it["sym"] == "BTC"), None)
    a = btc and btc["tf"].get("1d")
    if not a or not a.get("ma200"):
        return None
    up = a["price"] > a["ma200"]
    if not up:
        for it in items:
            for x in it["tf"].values():
                if "골든존" in x["signals"] or "전략 조합" in x["signals"]:
                    x["score"] -= 2 * (("골든존" in x["signals"]) + ("전략 조합" in x["signals"]))
                    x["signals"].append("BTC 하락장")
    return up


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


# ───────────── 투자자별 매매동향 (외국인·기관 순매수, 네이버 증권) ─────────────

def _num(x):
    x = str(x or "").replace(",", "").replace("+", "").strip()
    try:
        return float(x)
    except ValueError:
        return None


def naver_flows_api(code):
    d = get(f"https://m.stock.naver.com/api/stock/{code}/trend", {"pageSize": 10})
    rows = d if isinstance(d, list) else d.get("trendList") or d.get("result") or []
    out = []
    for x in rows:
        fr, ins = _num(x.get("foreignerPureBuyQuant")), _num(x.get("organPureBuyQuant"))
        if fr is None or ins is None:
            continue
        out.append({"d": str(x.get("bizdate", "")), "frgn": fr, "inst": ins, "c": _num(x.get("closePrice"))})
    return out


def naver_flows_html(code):
    body = get("https://finance.naver.com/item/frgn.naver", {"code": code}, raw=True)
    txt = body.decode("euc-kr", "ignore")
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", txt, re.S):
        dm = re.search(r"(\d{4})\.(\d{2})\.(\d{2})", tr)
        if not dm:
            continue
        cells = [re.sub(r"<[^>]+>|&nbsp;|\s", "", td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        nums = [_num(re.sub(r"[^0-9.+\-,]", "", x)) for x in cells[1:]]
        nums = [n for n in nums if n is not None]
        # 종가, 전일비, 등락률, 거래량, 기관, 외국인, 보유주수, 보유율
        if len(nums) >= 6:
            out.append({"d": "".join(dm.groups()), "c": nums[0], "inst": nums[4], "frgn": nums[5]})
    return out


def investor_flows(items):
    ok = 0
    for it in items:
        rows = None
        for fn in (naver_flows_api, naver_flows_html):
            try:
                rows = fn(it["sym"])
                if rows:
                    break
            except Exception as e:  # noqa: BLE001
                print(it["name"], fn.__name__, "실패:", e)
        if not rows:
            continue
        uniq = {}
        for r in rows:
            uniq.setdefault(r["d"], r)
        rows = sorted(uniq.values(), key=lambda r: r["d"], reverse=True)[:5]  # 최근 5거래일
        px = it["tf"]["1d"]["price"]
        fr = sum(r["frgn"] * (r["c"] or px) for r in rows) / 1e8  # 억원(대략)
        ins = sum(r["inst"] * (r["c"] or px) for r in rows) / 1e8
        streak = 0
        for r in rows:
            if r["frgn"] > 0:
                streak += 1
            else:
                break
        it["flow"] = {"frgn5": fr, "inst5": ins, "frgnStreak": streak, "days": len(rows)}
        a = it["tf"]["1d"]
        if fr > 0 and ins > 0:
            a["signals"].append("외인·기관 매수"); a["score"] += 1
        elif fr < 0 and ins < 0:
            a["signals"].append("외인·기관 매도"); a["score"] -= 1
        ok += 1
        time.sleep(0.15)
    print("매매동향 붙임:", ok)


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
    try:
        investor_flows(items)
    except Exception as e:  # noqa: BLE001
        print("매매동향 전체 실패:", e)
    print(f"주식 {len(items)}개 ({', '.join(sorted(srcs))})")
    return {"source": " · ".join(sorted(srcs)) or "-", "items": items}


# ───────────── 알림 (골든존 등 새 신호 → 휴대폰 푸시) ─────────────

ALERT_SIGS = CFG.get("alertSignals", ["전략 조합", "골든존", "과매도"])
ALERT_1D_ONLY = set(CFG.get("alert1dOnly", ["과매도"]))  # 4시간봉에서는 효과가 없던 신호
def load_backtest():
    """매주 자동 백테스트 결과(docs/data/backtest.json)가 있으면 그걸, 없으면 설정값을 씀."""
    f = ROOT / "docs" / "data" / "backtest.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"coins1d": CFG.get("backtest") or {}}


BACKTEST = load_backtest()
REGIME_OFF = {"전략 조합", "골든존"}  # BTC 하락장에서는 코인 알림을 보내지 않음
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
                new = [s for s in ALERT_SIGS if s in a["signals"] and s not in was and f"{base}|{s}" not in log
                       and not (s in ALERT_1D_ONLY and tf != "1d")
                       and not (kind == "coins" and data["coins"].get("btcUp") is False and s in REGIME_OFF)]
                if not new:
                    continue
                # 전략 조합이 뜨면 골든존은 같이 묶어서 한 번만
                top = new[0]
                for s in new:
                    log[f"{base}|{s}"] = now.isoformat(timespec="minutes")
                out.append({
                    "t": now.strftime("%m-%d %H:%M"), "kind": kind, "sym": it["sym"], "name": it["name"],
                    "tf": tf, "sig": top, "price": a["price"],
                    "text": f"{'🟣' if top == '전략 조합' else '🔵' if top == '과매도' else '🟡'} {it['name']} {TF_NAME.get(tf, tf)} {top}\n"
                            f"가격 {fmt_price(a['price'], krw)} · RSI {a['rsi']:.0f} · {a['fib']['zone']}\n"
                            f"신호: {', '.join(a['signals'])}"
                            + stop_line(a, krw) + bt_line(top, kind, tf),
                })
    data["alertLog"] = log
    hist = out + (old.get("alerts") or [])
    data["alerts"] = hist[:40]
    update_track(data, old, out, now)
    return out


def stop_line(a, krw):
    """손절 참고선: 가격 − ATR(평균 변동폭) × 2."""
    if not a.get("atr") or not a.get("price"):
        return ""
    sp = a["price"] - 2 * a["atr"]
    if sp <= 0:
        return ""
    return f"\n손절 참고 {fmt_price(sp, krw)} (−{(1 - sp / a['price']) * 100:.1f}%, ATR×2)"


def bt_line(sig, kind, tf):
    key = {("coins", "1d"): "coins1d", ("coins", "4h"): "coins4h", ("stocks", "1d"): "stocks1d"}.get((kind, tf))
    tb = BACKTEST.get(key) or {}
    b = (tb.get("items") or {}).get(sig)
    if not b:
        return ""
    cols = tb.get("cols") or ["7일", "30일"]
    return f"\n과거 검증: {cols[0]} 승률 {b['w7']}% · 중간 수익 {b['m7']:+}% (기준 {tb['base']['w7']}%)"


TRACK_DAYS = 7


def update_track(data, old, new, now):
    """보낸 알림의 7일 뒤 결과를 쌓아서 실제 승률을 계산 (데이터가 쌓일수록 믿을 만해짐)."""
    track = list(old.get("alertTrack") or [])
    for a in new:
        track.insert(0, {"at": now.isoformat(timespec="minutes"), "kind": a["kind"], "sym": a["sym"],
                         "name": a["name"], "tf": a["tf"], "sig": a["sig"], "p0": a["price"]})
    px = {}
    for kind in ("coins", "stocks"):
        for it in data[kind].get("items", []):
            d1 = it.get("tf", {}).get("1d")
            if d1:
                px[(kind, it["sym"])] = d1["price"]
    for x in track:
        if x.get("r7") is not None:
            continue
        if now - datetime.fromisoformat(x["at"]) >= timedelta(days=TRACK_DAYS):
            p = px.get((x["kind"], x["sym"]))
            if p and x.get("p0"):
                x["p7"] = p
                x["r7"] = round((p / x["p0"] - 1) * 100, 2)
                x["done"] = now.isoformat(timespec="minutes")
    data["alertTrack"] = track[:500]
    stats = {}
    for x in data["alertTrack"]:
        if x.get("r7") is None:
            continue
        s = stats.setdefault(x["sig"], [])
        s.append(x["r7"])
    data["trackStats"] = {k: {"n": len(v), "win": round(sum(1 for r in v if r > 0) / len(v) * 100),
                              "med": sorted(v)[len(v) // 2]} for k, v in stats.items()}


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
            "ntfyTopic": CFG.get("ntfyTopic", ""), "alertSignals": ALERT_SIGS,
            "backtest": BACKTEST}
    for key, fn in (("coins", lambda: coins(old)), ("stocks", stocks)):
        try:
            res = fn()
            # 이번에 통째로 실패하면 지난 데이터 유지
            data[key] = res if res["items"] else old.get(key, res)
        except Exception as e:  # noqa: BLE001
            print(key, "전체 실패:", e)
            data[key] = old.get(key, {"source": "-", "items": []})
    data["oiHist"] = data["coins"].pop("oiHist", None) or old.get("oiHist") or {}
    try:
        alerts = find_alerts(data, old)
    except Exception as e:  # noqa: BLE001
        print("알림 계산 실패:", e)
        alerts = []
        # 실패해도 쌓아 온 알림 기록은 지움 없이 넘김
        for k in ("alertLog", "alerts", "alertTrack", "trackStats"):
            if k in old and k not in data:
                data[k] = old[k]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if not data["coins"]["items"] and not data["stocks"]["items"]:
        sys.exit("데이터를 하나도 받지 못했습니다")
    if os.environ.get("TEST_PUSH") == "1":
        push([{"name": "테스트", "sig": "알림 연결 확인", "text": "✅ 시장 레이더 알림이 잘 연결됐습니다.\n골든존·전략 조합·과매도가 새로 뜨면 이렇게 옵니다."}])
    push(alerts)


if __name__ == "__main__":
    main()
