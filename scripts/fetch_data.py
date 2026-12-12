"""경매 레이더 데이터 수집 스크립트.

GitHub Actions가 매일 새벽 실행합니다.
- 국토부 아파트 매매 실거래가(상세) → 단지별 최근 시세
- 온비드 공고목록 → 부동산 공매 공고
결과는 docs/data/*.json 으로 저장되고, docs/index.html 지도가 읽어서 보여줍니다.

인증키는 GitHub Secrets 의 DATA_GO_KR_KEY 에서 읽습니다. 코드에 키를 적지 마세요.
"""

import json
import os
import statistics
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "docs" / "data"
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))

SERVICE_KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
TRADE_URL = "https://apis.data.go.kr/1613000/RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
UA = "auction-radar-personal/1.0 (github.com/NewHIGHOne/auction-radar)"


def http_get(url: str, params: dict, timeout: int = 30) -> bytes:
    query = urllib.parse.urlencode(params, safe=":,")
    req = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:  # 네트워크 일시 오류는 재시도
            if attempt == 2:
                raise
            print(f"  재시도({attempt + 1}): {exc}")
            time.sleep(3)
    return b""


def recent_months(n: int) -> list[str]:
    months, d = [], date.today().replace(day=1)
    for _ in range(n):
        months.append(d.strftime("%Y%m"))
        d = (d - timedelta(days=1)).replace(day=1)
    return months


def to_int(text: str | None) -> int:
    try:
        return int(str(text).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0


def to_float(text: str | None) -> float:
    try:
        return float(str(text).strip())
    except (TypeError, ValueError):
        return 0.0


# ---------------------------------------------------------------- 실거래가
def fetch_trades(lawd_cd: str, ymd: str) -> list[dict]:
    rows, page = [], 1
    while True:
        raw = http_get(TRADE_URL, {
            "serviceKey": SERVICE_KEY, "LAWD_CD": lawd_cd, "DEAL_YMD": ymd,
            "pageNo": page, "numOfRows": 1000,
        })
        root = ET.fromstring(raw)
        code = root.findtext(".//resultCode") or ""
        if code not in ("00", "000"):
            print(f"  [{lawd_cd} {ymd}] 오류 {code}: {root.findtext('.//resultMsg')}")
            break
        items = root.findall(".//item")
        for it in items:
            if (it.findtext("cdealType") or "").strip():  # 해제된 거래 제외
                continue
            rows.append({
                "apt": (it.findtext("aptNm") or "").strip(),
                "dong": (it.findtext("umdNm") or "").strip(),
                "jibun": (it.findtext("jibun") or "").strip(),
                "area": to_float(it.findtext("excluUseAr")),
                "price": to_int(it.findtext("dealAmount")),  # 만원
                "floor": to_int(it.findtext("floor")),
                "built": to_int(it.findtext("buildYear")),
                "date": f"{it.findtext('dealYear')}-{int(to_int(it.findtext('dealMonth'))):02d}-{int(to_int(it.findtext('dealDay'))):02d}",
            })
        total = to_int(root.findtext(".//totalCount"))
        if page * 1000 >= total or not items:
            break
        page += 1
    return rows


def area_band(area: float) -> str:
    if area < 50:
        return "소형(~15평)"
    if area < 70:
        return "20평대 초"
    if area < 90:
        return "국평(24~27평)"
    if area < 120:
        return "30평대"
    return "대형(40평+)"


def summarize(region: dict, rows: list[dict]) -> list[dict]:
    complexes: dict[tuple, dict] = {}
    for r in rows:
        key = (r["dong"], r["apt"], r["jibun"])
        c = complexes.setdefault(key, {
            "region": region["name"], "dong": r["dong"], "apt": r["apt"],
            "jibun": r["jibun"], "built": r["built"], "trades": [],
        })
        c["trades"].append(r)

    result = []
    for c in complexes.values():
        trades = sorted(c["trades"], key=lambda t: t["date"], reverse=True)
        bands: dict[str, list[dict]] = {}
        for t in trades:
            bands.setdefault(area_band(t["area"]), []).append(t)
        band_stats = []
        for band, ts in bands.items():
            prices = [t["price"] for t in ts]
            per_pyeong = [t["price"] / (t["area"] / 3.3058) for t in ts if t["area"]]
            band_stats.append({
                "band": band,
                "count": len(ts),
                "median": int(statistics.median(prices)),
                "min": min(prices),
                "max": max(prices),
                "perPyeong": int(statistics.median(per_pyeong)) if per_pyeong else 0,
                "latest": ts[0],
            })
        band_stats.sort(key=lambda b: -b["count"])
        result.append({
            "region": c["region"], "dong": c["dong"], "apt": c["apt"],
            "jibun": c["jibun"], "built": c["built"],
            "count": len(trades), "bands": band_stats,
            "recent": trades[:8],
        })
    return result


# ---------------------------------------------------------------- 좌표 변환
def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def geocode(query: str, cache: dict):
    if query in cache:
        return cache[query]
    time.sleep(1.1)  # Nominatim 이용 규칙: 초당 1회 이하
    try:
        raw = http_get(NOMINATIM_URL, {
            "q": query, "format": "json", "limit": 1, "countrycodes": "kr",
        }, timeout=20)
        hits = json.loads(raw)
        cache[query] = [float(hits[0]["lat"]), float(hits[0]["lon"])] if hits else None
    except Exception as exc:
        print(f"  좌표 실패 {query}: {exc}")
        return None  # 실패는 캐시하지 않고 다음에 재시도
    return cache[query]


def attach_coords(complexes: list[dict], regions: dict) -> None:
    """동 중심 좌표로 먼저 전부 표시하고, 남는 횟수로 단지 정확 위치를 조금씩 채웁니다."""
    cache_path = DATA_DIR / "geocache.json"
    cache = load_json(cache_path, {})
    budget = CONFIG.get("geocodeBudgetPerRun", 400)

    def lookup(q: str):
        nonlocal budget
        if q in cache:
            return cache[q]
        if budget <= 0:
            return None
        budget -= 1
        return geocode(q, cache)

    # 1) 동 중심 좌표 (동 개수만큼만 조회)
    for c in complexes:
        city = regions[c["region"]]["geoName"]
        c["_dongq"] = f"{city} {c['dong']}"
        lookup(c["_dongq"])
    # 2) 거래 많은 단지부터 단지 위치 조회
    for c in sorted(complexes, key=lambda x: -x["count"]):
        city = regions[c["region"]]["geoName"]
        exact = lookup(f"{city} {c['dong']} {c['apt']}")
        dong = cache.get(c.pop("_dongq"))
        if exact:
            c["lat"], c["lng"], c["approx"] = exact[0], exact[1], False
        elif dong:
            # 같은 동 단지가 한 점에 겹치지 않게 이름 기준으로 살짝 흩어 놓음
            h = sum(ord(ch) for ch in c["apt"])
            c["lat"] = dong[0] + ((h % 21) - 10) * 0.0006
            c["lng"] = dong[1] + (((h // 21) % 21) - 10) * 0.0007
            c["approx"] = True
        else:
            c["lat"] = c["lng"] = None
    cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")


# ---------------------------------------------------------------- 온비드 공매
def fetch_onbid() -> list[dict]:
    today = date.today()
    params = {
        "serviceKey": SERVICE_KEY, "pageNo": 1, "numOfRows": 200, "resultType": "json",
        "cltrTypeCd": "0001",  # 부동산
        "prptDivCd": CONFIG.get("onbidPrptDivCd", "0001,0002,0003,0004,0005,0006,0007,0008,0010,0011"),
        "opbdDtStart": today.strftime("%Y%m%d"),
        "opbdDtEnd": (today + timedelta(days=60)).strftime("%Y%m%d"),
    }
    # 공식 문서에 세부 경로가 안 나와 있어 후보 경로를 차례로 시도합니다.
    base = "https://apis.data.go.kr/B010003/OnbidPbancListSrvc2"
    candidates = [CONFIG.get("onbidOperation")] if CONFIG.get("onbidOperation") else []
    candidates += ["getOnbidPbancList2", "getOnbidPbancList", "getPbancList", "getPbancList2"]
    data = None
    for op in candidates:
        try:
            raw = http_get(f"{base}/{op}", params)
            data = json.loads(raw)
            print(f"  온비드 경로 사용: {op}")
            break
        except Exception as exc:
            print(f"  온비드 경로 {op} 실패: {str(exc)[:120]}")
    if data is None:
        return []
    body = data.get("response", data).get("body", {}) if isinstance(data, dict) else {}
    items = body.get("items", [])
    if isinstance(items, dict):
        items = items.get("item", [])
    if isinstance(items, dict):
        items = [items]
    keywords = [r["name"] for r in CONFIG["regions"]]
    out = []
    for it in items:
        text = json.dumps(it, ensure_ascii=False)
        if it.get("dspsMthodCd") not in (None, "0001"):  # 매각만 (임대 제외)
            continue
        if any(k.replace("시", "") in text for k in keywords):
            out.append(it)
    print(f"  온비드: 전체 {len(items)}건 중 관심지역 {len(out)}건")
    return out


# ---------------------------------------------------------------- 실행
def main() -> int:
    if not SERVICE_KEY:
        print("DATA_GO_KR_KEY 가 없습니다. GitHub Secrets 에 등록했는지 확인하세요.")
        return 1
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    regions = {r["name"]: r for r in CONFIG["regions"]}

    all_complexes = []
    for region in CONFIG["regions"]:
        rows = []
        for ymd in recent_months(CONFIG.get("months", 6)):
            for code in region["lawdCd"]:
                rows += fetch_trades(code, ymd)
        print(f"{region['name']}: 거래 {len(rows)}건")
        all_complexes += summarize(region, rows)

    attach_coords(all_complexes, regions)
    (DATA_DIR / "trades.json").write_text(json.dumps({
        "updated": date.today().isoformat(),
        "months": CONFIG.get("months", 6),
        "complexes": all_complexes,
    }, ensure_ascii=False), encoding="utf-8")

    onbid = fetch_onbid()
    (DATA_DIR / "onbid.json").write_text(json.dumps({
        "updated": date.today().isoformat(), "items": onbid,
    }, ensure_ascii=False), encoding="utf-8")
    print("완료")
    return 0


if __name__ == "__main__":
    sys.exit(main())
