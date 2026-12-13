"""카드 레이더 데이터 수집 (포켓몬·원피스 박스 리셀 참고용, 정보 전용).

시세: 네이버 쇼핑 검색 API(공식) — 판매 중인 박스의 최저가·중간가
뉴스: 네이버 뉴스 검색 API(공식)
환율: frankfurter.app(유럽중앙은행 공개 환율) → 막히면 open.er-api.com
인증키: 환경변수 NAVER_CLIENT_ID / NAVER_CLIENT_SECRET (없으면 발매 일정·정가만 저장)
결과: docs/data/cards.json
"""
import html
import json
import os
import re
import statistics
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "cards.json"
CFG = json.loads((ROOT / "cards_config.json").read_text(encoding="utf-8"))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
KST = timezone(timedelta(hours=9))
NID = os.environ.get("NAVER_CLIENT_ID", "").strip()
NSEC = os.environ.get("NAVER_CLIENT_SECRET", "").strip()
errors = []


def get(url, params=None, headers=None, timeout=20, tries=3):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url[:80]} → {last}")


def clean(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def norm(s):
    return re.sub(r"\s+", "", s or "").lower()


# ───────────── 환율 ─────────────

def jpy_krw(prev):
    for url, pick in (("https://api.frankfurter.app/latest?from=JPY&to=KRW", lambda d: d["rates"]["KRW"]),
                      ("https://open.er-api.com/v6/latest/JPY", lambda d: d["rates"]["KRW"])):
        try:
            v = float(pick(get(url)))
            if 3 < v < 30:
                return round(v, 4)
        except Exception as e:  # noqa: BLE001
            errors.append(f"환율: {e}")
    return prev or 9.3


# ───────────── 네이버 쇼핑 ─────────────

def naver(kind, query, display):
    return get(f"https://openapi.naver.com/v1/search/{kind}.json",
               {"query": query, "display": display, "sort": "sim" if kind == "shop" else "date"},
               {"X-Naver-Client-Id": NID, "X-Naver-Client-Secret": NSEC})


BOXWORDS = ["박스", "box", "상자", "1bx"]
MULTI = re.compile(r"(?<![\d.])([2-9]|[1-9]\d)(박스|box|bx|상자|개세트|개묶음|개입세트)")


def market(p, cost):
    """네이버 쇼핑에서 이 박스로 보이는 판매글만 골라 가격 통계."""
    d = naver("shop", p["query"], 60)
    ex = [norm(w) for w in CFG["excludeCommon"] + p.get("exclude", [])]
    must = [norm(w) for w in p.get("must", [])]
    any_ = [norm(w) for w in p.get("mustAny", [])]
    rows = []
    for it in d.get("items", []):
        t = clean(it.get("title"))
        n = norm(t)
        if not any(w in n for w in BOXWORDS):
            continue
        if MULTI.search(n) or any(w and w in n for w in ex) or not all(w in n for w in must):
            continue
        if any_ and not any(w in n for w in any_):
            continue
        try:
            price = int(it.get("lprice") or 0)
        except ValueError:
            continue
        # 낱팩·여러 박스 묶음 걸러내기: 정가의 60% 미만, 12배 초과는 제외
        if price < cost * 0.6 or price > cost * 12:
            continue
        rows.append({"t": t, "p": price, "mall": it.get("mallName") or "", "url": it.get("link") or ""})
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
    target = (date.today() - timedelta(days=days)).isoformat()
    older = [v for d, v in hist if d <= target]
    return older[-1] if older else None


def analyze(p, fx, fees, prev_hist):
    today = datetime.now(KST).date()
    rel = date.fromisoformat(p["release"])
    dday = (rel - today).days
    cost = p["price"] if p["currency"] == "KRW" else landed_jp(p["price"], fx, fees)
    o = {k: p[k] for k in ("id", "game", "ed", "name", "release", "price", "currency", "query")}
    o.update({"src": p.get("src"), "cost": cost, "dday": dday, "hist": prev_hist[-90:], "tags": [], "score": None})
    if NID and NSEC:
        try:
            m = market(p, cost)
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
        net = m["med"] * (1 - fees["sellPct"] / 100) - fees["shipKrw"] - cost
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
        if m["n"] <= 4:
            score += 1
            tags.append("매물 적음")
        if dday >= -30:
            score -= 1
        o["score"] = score
    return o


def news():
    out, seen = [], set()
    for q in CFG["news"]:
        try:
            for it in naver("news", q, 10).get("items", []):
                t = clean(it.get("title"))
                if norm(t) in seen:
                    continue
                seen.add(norm(t))
                try:
                    ts = datetime.strptime(it["pubDate"], "%a, %d %b %Y %H:%M:%S %z").astimezone(KST)
                except Exception:  # noqa: BLE001
                    continue
                out.append({"t": t, "d": clean(it.get("description"))[:120], "url": it.get("originallink") or it.get("link"),
                            "ts": ts.isoformat(timespec="minutes"), "q": q})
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
    fx = jpy_krw(prev.get("fx"))
    prods = [analyze(p, fx, fees, ph.get(p["id"], [])) for p in CFG["products"]]
    has = bool(NID and NSEC)
    data = {
        "updated": datetime.now(KST).isoformat(timespec="minutes"),
        "fx": fx, "fees": fees, "hasKey": has,
        "products": prods,
        "news": news() if has else prev.get("news", []),
        "errors": errors[:20],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"카드 {len(prods)}개, 시세 {'있음' if has else '키 없음'}, 오류 {len(errors)}건")
    for e in errors:
        print(" -", e)


if __name__ == "__main__":
    main()
