"""카드 레이더 데이터 수집 (포켓몬·원피스 박스 리셀 참고용, 정보 전용).

시세: 이베이 Browse API(공식) — 지금 판매 중인 박스 가격(배송비 포함, 원화 환산)
뉴스: 구글 뉴스 RSS(공식 구독 주소, 키 불필요)
환율: frankfurter.app(유럽중앙은행 공개 환율) → 막히면 open.er-api.com
인증키: 환경변수 EBAY_CLIENT_ID / EBAY_CLIENT_SECRET (없으면 발매 일정·정가·뉴스만 저장)
결과: docs/data/cards.json
"""
import base64
import html
import json
import os
import re
import statistics
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "cards.json"
CFG = json.loads((ROOT / "cards_config.json").read_text(encoding="utf-8"))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
KST = timezone(timedelta(hours=9))
EID = os.environ.get("EBAY_CLIENT_ID", "").strip()
ESEC = os.environ.get("EBAY_CLIENT_SECRET", "").strip()
errors = []


def get(url, params=None, headers=None, timeout=20, tries=3, data=None, raw=False):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept": "application/json", **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
            return body if raw else json.loads(body)
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url[:80]} → {last}")


def clean(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def norm(s):
    return re.sub(r"\s+", "", s or "").lower()


# ───────────── 환율 ─────────────

def rates(prev):
    """1엔, 1달러가 몇 원인지."""
    for url in ("https://api.frankfurter.app/latest?from=KRW&to=JPY,USD", "https://open.er-api.com/v6/latest/KRW"):
        try:
            r = get(url)["rates"]
            jpy, usd = round(1 / float(r["JPY"]), 4), round(1 / float(r["USD"]), 2)
            if 3 < jpy < 30 and 800 < usd < 3000:
                return jpy, usd
        except Exception as e:  # noqa: BLE001
            errors.append(f"환율: {e}")
    return prev.get("fx") or 9.3, prev.get("usd") or 1450


# ───────────── 이베이 ─────────────

_tok = {}


def ebay_token():
    if "t" not in _tok:
        auth = base64.b64encode(f"{EID}:{ESEC}".encode()).decode()
        d = get("https://api.ebay.com/identity/v1/oauth2/token", tries=2,
                data=urllib.parse.urlencode({"grant_type": "client_credentials",
                                             "scope": "https://api.ebay.com/oauth/api_scope"}).encode(),
                headers={"Authorization": f"Basic {auth}", "Content-Type": "application/x-www-form-urlencoded"})
        _tok["t"] = d["access_token"]
    return _tok["t"]


BOXWORDS = ["booster box", "display", "box", "30 packs", "20 packs", "24 packs"]
MULTI = re.compile(r"(?<![\d.])([2-9]|[1-9]\d)\s*(x\s*)?(booster\s*)?(boxes|box lot|bx)\b|\bcase\b|\bx\s*[2-9]\b|\b[2-9]\s*x\b|\blot\b|\bbundle\b|\s&\s*op-?\d")


def market(p, cost, usd):
    """이베이에서 이 박스로 보이는 판매글만 골라 원화 가격 통계 (상품가 + 배송비)."""
    d = get("https://api.ebay.com/buy/browse/v1/item_summary/search",
            {"q": p["ebay"], "limit": 100, "filter": "buyingOptions:{FIXED_PRICE},conditions:{NEW}"},
            {"Authorization": f"Bearer {ebay_token()}", "X-EBAY-C-MARKETPLACE-ID": "EBAY_US"})
    ex = [w.lower() for w in CFG["excludeCommon"] + p.get("ebayEx", [])]
    must = [w.lower() for w in p.get("ebayMust", [])]
    lang = p.get("ebayLang", "").lower()
    rows = []
    for it in d.get("itemSummaries", []):
        t = clean(it.get("title"))
        n = t.lower()
        if not any(w in n for w in BOXWORDS) or MULTI.search(n):
            continue
        if any(w in n for w in ex) or (must and not any(w in n for w in must)) or (lang and lang not in n):
            continue
        try:
            pr = it["price"]
            if pr.get("currency") != "USD":
                continue
            v = float(pr["value"])
            ship = 0.0
            for so in it.get("shippingOptions") or []:
                c = so.get("shippingCost") or {}
                if c.get("currency") == "USD":
                    ship = float(c.get("value") or 0)
                    break
        except (KeyError, ValueError, TypeError):
            continue
        krw = round((v + ship) * usd)
        # 낱팩·묶음 걸러내기: 원가의 50% 미만, 15배 초과는 제외
        if krw < cost * 0.5 or krw > cost * 15:
            continue
        loc = (it.get("itemLocation") or {}).get("country", "")
        rows.append({"t": t, "p": krw, "usd": round(v + ship, 2), "mall": f"{loc} · 배송비 ${ship:g}" if loc else f"배송비 ${ship:g}",
                     "url": it.get("itemWebUrl") or ""})
    rows.sort(key=lambda r: r["p"])
    if not rows:
        return None
    cheap = [r["p"] for r in rows[:10]]
    return {"low": rows[0]["p"], "med": int(statistics.median(cheap)), "n": len(rows), "top": rows[:5]}


# ───────────── 계산 ─────────────

def landed_jp(price_jpy, fx, fees):
    """일본에서 들여올 때 원가(상품+배송) → 관세 → 부가세."""
    base = price_jpy * fx + fees["jpShipKrw"]
    duty = base * fees["dutyPct"] / 100
    vat = (base + duty) * fees["vatPct"] / 100
    return round(base + duty + vat)


def back(hist, days):
    """days일 전(가장 가까운 과거) 값."""
    if not hist:
        return None
    target = (datetime.now(KST).date() - timedelta(days=days)).isoformat()
    older = [v for d, v in hist if d <= target]
    return older[-1] if older else None


def analyze(p, fx, usd, fees, prev_hist):
    today = datetime.now(KST).date()
    rel = date.fromisoformat(p["release"])
    dday = (rel - today).days
    cost = p["price"] if p["currency"] == "KRW" else landed_jp(p["price"], fx, fees)
    o = {k: p.get(k) for k in ("id", "game", "ed", "name", "release", "price", "currency", "kq", "ebay")}
    o.update({"src": p.get("src"), "cost": cost, "dday": dday, "hist": prev_hist[-90:], "tags": [], "score": None})
    if EID and ESEC:
        try:
            m = market(p, cost, usd)
        except Exception as e:  # noqa: BLE001
            m = None
            errors.append(f"{p['name']}: {e}")
        o["m"] = m
        if m:
            day = today.isoformat()
            h = [x for x in prev_hist if x[0] != day] + [[day, m["med"]]]
            o["hist"] = h[-180:]
    else:
        o["m"] = None

    tags, score = o["tags"], 0
    if dday > 0:
        tags.append(f"발매 예정 D-{dday}")
    elif dday >= -30:
        tags.append("발매 직후(변동 큼)")
    m = o["m"]
    if m:
        # 이베이로 해외에 팔 때: 판매가 − 이베이 수수료 − 국제배송비 − 원가
        net = m["med"] * (1 - fees["ebayFeePct"] / 100) - fees["intlShipKrw"] - cost
        o["premium"] = round((m["med"] / cost - 1) * 100, 1)
        o["net"] = round(net)
        o["margin"] = round(net / cost * 100, 1)
        w1, w4 = back(o["hist"][:-1], 7), back(o["hist"][:-1], 28)
        o["chg7"] = round((m["med"] / w1 - 1) * 100, 1) if w1 else None
        o["chg28"] = round((m["med"] / w4 - 1) * 100, 1) if w4 else None
        mg = o["margin"]
        score += 3 if mg >= 50 else 2 if mg >= 25 else 1 if mg >= 10 else -2 if mg < 0 else 0
        if mg >= 25:
            tags.append("마진 큼")
        if o["premium"] <= 0:
            tags.append("정가 이하")
        c7 = o["chg7"]
        if c7 is not None:
            if c7 >= 5:
                score += 1
                tags.append("오르는 중")
            elif c7 <= -15:
                score -= 2
                tags.append("급락 중")
            elif c7 <= -5:
                score -= 1
                tags.append("내리는 중")
        if m["n"] <= 3:
            # 이베이 판매글이 몇 개 없으면 비싸게 올려둔 글 몇 개가 시세처럼 보일 수 있음
            score -= 1
            tags.append("시세 불확실(판매글 적음)")
        if dday >= -30:
            score -= 1
        o["score"] = score
    return o


def news():
    out, seen = [], set()
    for q in CFG["news"]:
        try:
            body = get("https://news.google.com/rss/search", {"q": q + " when:30d", "hl": "ko", "gl": "KR", "ceid": "KR:ko"}, raw=True)
            for it in ET.fromstring(body).iter("item"):
                t = clean(it.findtext("title"))
                src = clean(it.findtext("source"))
                if src and t.endswith(" - " + src):
                    t = t[: -len(src) - 3]
                if not t or norm(t) in seen:
                    continue
                seen.add(norm(t))
                try:
                    ts = datetime.strptime(it.findtext("pubDate"), "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=timezone.utc).astimezone(KST)
                except Exception:  # noqa: BLE001
                    continue
                out.append({"t": t, "d": src, "url": it.findtext("link"), "ts": ts.isoformat(timespec="minutes"), "q": q})
        except Exception as e:  # noqa: BLE001
            errors.append(f"뉴스 {q}: {e}")
    out.sort(key=lambda x: x["ts"], reverse=True)
    return out[:20]


def main():
    prev = {}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            prev = {}
    ph = {p["id"]: p.get("hist", []) for p in prev.get("products", [])}
    fees = CFG["fees"]
    fx, usd = rates(prev)
    prods = [analyze(p, fx, usd, fees, ph.get(p["id"], [])) for p in CFG["products"]]
    has = bool(EID and ESEC)
    data = {
        "updated": datetime.now(KST).isoformat(timespec="minutes"),
        "fx": fx, "usd": usd, "fees": fees, "hasKey": has,
        "products": prods,
        "news": news() or prev.get("news", []),
        "errors": errors[:20],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"카드 {len(prods)}개, 시세 {'있음' if has else '키 없음'}, 오류 {len(errors)}건")
    for e in errors:
        print(" -", e)


if __name__ == "__main__":
    main()
