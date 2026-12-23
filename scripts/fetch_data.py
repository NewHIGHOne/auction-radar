"""경매 레이더 데이터 수집 스크립트 (GitHub Actions가 매일 새벽 실행).

1) 국토부 실거래가: 아파트·연립다세대·오피스텔(단지별) + 단독다가구·토지·상업업무용(동별)
2) 법원경매: 관심 지역 진행 물건 (감정가·최저가·유찰·매각기일) + 시세 매칭 → 예상 수익률·리스크
3) 온비드 공매: 부동산(관심 지역) + 자동차·동산

결과: docs/data/trades.json, auction.json, onbid.json
인증키: GitHub Secrets 의 DATA_GO_KR_KEY (코드에 키를 적지 마세요)
"""

import json
import os
import random
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from http.cookiejar import CookieJar
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import court_rights  # noqa: E402  매각물건명세서·현황조사서 자동 권리판정

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "docs" / "data"
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
SERVICE_KEY = os.environ.get("DATA_GO_KR_KEY", "").strip()
UA = "auction-radar-personal/1.0 (github.com/NewHIGHOne/auction-radar)"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
PYEONG = 3.3058


RUN_START = time.time()
RUN_BUDGET_MIN = CONFIG.get("runBudgetMin", 48)  # 이 시간이 지나면 권리분석을 멈추고 다음 날 이어서 함 (작업 제한 60분보다 짧게)


def over_budget() -> bool:
    return time.time() - RUN_START > RUN_BUDGET_MIN * 60


def data_tries() -> int:
    """공공데이터포털이 접속을 자주 끊어 한 달치 거래가 통째로 빠지던 문제: 시간이 넉넉하면 4번, 30분이 지나면 2번 시도."""
    return 4 if time.time() - RUN_START < 30 * 60 else 2


def today() -> date:
    """한국 날짜 (GitHub 서버는 UTC라 새벽에 돌면 전날로 찍히는 문제 방지)"""
    return datetime.now(ZoneInfo("Asia/Seoul")).date()


# ================================================================ 공통
def http_get(url: str, params: dict, timeout: int = 30, tries: int = 3) -> bytes:
    query = urllib.parse.urlencode(params, safe=":,")
    req = urllib.request.Request(f"{url}?{query}", headers={"User-Agent": UA})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:
            if attempt == tries - 1:
                raise
            print(f"  재시도({attempt + 1}): {exc}")
            time.sleep(3)
    return b""


def recent_months(n: int) -> list[str]:
    months, d = [], today().replace(day=1)
    for _ in range(n):
        months.append(d.strftime("%Y%m"))
        d = (d - timedelta(days=1)).replace(day=1)
    return months


def to_int(text) -> int:
    try:
        return int(float(str(text).replace(",", "").strip()))
    except (TypeError, ValueError):
        return 0


def to_float(text) -> float:
    try:
        return float(str(text).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(name: str, obj) -> None:
    (DATA_DIR / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


# ================================================================ 1. 실거래가
# 종류: (API 경로, 이름 필드, 면적 필드, 보조정보 필드, 묶는 방식)
RTMS = {
    "아파트": ("RTMSDataSvcAptTradeDev/getRTMSDataSvcAptTradeDev", "aptNm", "excluUseAr", None, "complex"),
    # 연립다세대는 2025년 이후 주소가 RTMSDataSvcRHTrade2 로 바뀜 (공공데이터포털 15126467 확인). 세부 이름이 문서에 없어 차례로 시도
    "연립다세대": (["RTMSDataSvcRHTrade2/getRTMSDataSvcRHTrade2", "RTMSDataSvcRHTrade2/getRTMSDataSvcRHTrade",
                "RTMSDataSvcRHTrade/getRTMSDataSvcRHTrade"], "mhouseNm", "excluUseAr", None, "complex"),
    "오피스텔": ("RTMSDataSvcOffiTrade/getRTMSDataSvcOffiTrade", "offiNm", "excluUseAr", None, "complex"),
    "단독다가구": ("RTMSDataSvcSHTrade/getRTMSDataSvcSHTrade", None, "totalFloorAr", "houseType", "dong"),
    "토지": ("RTMSDataSvcLandTrade/getRTMSDataSvcLandTrade", None, "dealArea", "jimok", "dong"),
    "상업업무용": ("RTMSDataSvcNrgTrade/getRTMSDataSvcNrgTrade", None, "buildingAr", "buildingUse", "dong"),
}
RTMS_BASE = "https://apis.data.go.kr/1613000/"
# 전월세 (공공데이터포털 15126474 아파트 / 15126473 연립다세대 / 15126475 오피스텔, 각각 활용신청 필요 · 자동승인)
RENT = {
    "아파트": ("RTMSDataSvcAptRent/getRTMSDataSvcAptRent", "aptNm"),
    "연립다세대": ("RTMSDataSvcRHRent/getRTMSDataSvcRHRent", "mhouseNm"),
    "오피스텔": ("RTMSDataSvcOffiRent/getRTMSDataSvcOffiRent", "offiNm"),
    "단독다가구": ("RTMSDataSvcSHRent/getRTMSDataSvcSHRent", None),  # 15126472 — 원룸 월세 시세용
}


def fetch_rent(kind: str, lawd_cd: str, ymd: str) -> list[dict]:
    path, name_f = RENT[kind]
    rows, page = [], 1
    while True:
        try:
            raw = http_get(RTMS_BASE + path, {"serviceKey": SERVICE_KEY, "LAWD_CD": lawd_cd, "DEAL_YMD": ymd,
                                              "pageNo": page, "numOfRows": 1000}, tries=data_tries())
        except Exception as exc:
            if "403" in str(exc) or "401" in str(exc):
                raise NotApproved(str(exc))
            print(f"  [전월세 {kind} {lawd_cd} {ymd}] 실패: {exc}")
            break
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            raise NotApproved(raw[:120].decode("utf-8", "ignore"))
        code = (root.findtext(".//resultCode") or root.findtext(".//returnReasonCode") or "").strip()
        if code not in ("00", "000", "03"):
            msg = root.findtext(".//resultMsg") or root.findtext(".//returnAuthMsg") or ""
            if code in ("20", "22", "30", "31", "32") or "SERVICE" in msg.upper():
                raise NotApproved(f"{code} {msg}")
            break
        items = root.findall(".//item")
        for it in items:
            rows.append({
                "kind": kind, "name": (it.findtext(name_f) or "").strip() if name_f else "", "dong": (it.findtext("umdNm") or "").strip(),
                "area": to_float(it.findtext("excluUseAr") or it.findtext("totalFloorAr") or it.findtext("contractArea")),
                "deposit": to_int(it.findtext("deposit")), "rent": to_int(it.findtext("monthlyRent")),
            })
        if page * 1000 >= to_int(root.findtext(".//totalCount")) or not items:
            break
        page += 1
    return rows


RENT_DONG: dict = {}  # (종류, 지역, 동, 평형대) → 동 전체 전월세 중간값 (같은 건물 자료가 없을 때 사용)


def _rent_stat(rs: list[dict]) -> dict:
    je = [r["deposit"] for r in rs if r["rent"] == 0]
    wo = [r for r in rs if r["rent"] > 0]
    return {"jeonse": int(statistics.median(je)) if je else None, "jn": len(je),
            "wolDep": int(statistics.median([r["deposit"] for r in wo])) if wo else None,
            "wolRent": int(statistics.median([r["rent"] for r in wo])) if wo else None, "wn": len(wo)}


def attach_rents(complexes: list[dict], region: str, rows: list[dict]) -> None:
    """단지·평형대별 전세 보증금 중간값, 월세(보증금·월세) 중간값을 붙임."""
    dong_groups: dict[tuple, list[dict]] = {}
    for r in rows:
        if r["area"]:
            band = "원룸" if r["kind"] == "단독다가구" and r["area"] <= 33 else area_band(r["area"])
            dong_groups.setdefault((r["kind"], region, r["dong"], band), []).append(r)
    for key, rs in dong_groups.items():
        RENT_DONG["|".join(key)] = _rent_stat(rs)
    groups: dict[tuple, dict[str, list[dict]]] = {}
    for r in rows:
        if r["area"]:
            groups.setdefault((r["kind"], r["dong"], r["name"]), {}).setdefault(area_band(r["area"]), []).append(r)
    for c in complexes:
        if c["region"] != region:
            continue
        g = groups.get((c["type"], c["dong"], c["apt"]))
        if not g:
            continue
        rents = []
        for band, rs in g.items():
            je = [r["deposit"] for r in rs if r["rent"] == 0]
            wo = [r for r in rs if r["rent"] > 0]
            rents.append({
                "band": band, "area": round(statistics.median([r["area"] for r in rs]), 1),
                "jeonse": int(statistics.median(je)) if je else None, "jn": len(je),
                "wolDep": int(statistics.median([r["deposit"] for r in wo])) if wo else None,
                "wolRent": int(statistics.median([r["rent"] for r in wo])) if wo else None, "wn": len(wo),
            })
        c["rents"] = sorted(rents, key=lambda x: -(x["jn"] + x["wn"]))


class NotApproved(Exception):
    pass


WORKING_PATH: dict = {}


def fetch_rtms(kind: str, lawd_cd: str, ymd: str) -> list[dict]:
    paths, name_f, area_f, sub_f, _ = RTMS[kind]
    if isinstance(paths, str):
        return _fetch_rtms(paths, kind, lawd_cd, ymd, name_f, area_f, sub_f)
    if kind in WORKING_PATH:
        return _fetch_rtms(WORKING_PATH[kind], kind, lawd_cd, ymd, name_f, area_f, sub_f)
    last = None
    for path in paths:
        try:
            rows = _fetch_rtms(path, kind, lawd_cd, ymd, name_f, area_f, sub_f)
            WORKING_PATH[kind] = path
            print(f"  {kind} 주소 사용: {path}")
            return rows
        except NotApproved as exc:
            last = exc
    raise last


def _fetch_rtms(path, kind, lawd_cd, ymd, name_f, area_f, sub_f) -> list[dict]:
    rows, page = [], 1
    while True:
        try:
            raw = http_get(RTMS_BASE + path, {
                "serviceKey": SERVICE_KEY, "LAWD_CD": lawd_cd, "DEAL_YMD": ymd,
                "pageNo": page, "numOfRows": 1000,
            }, tries=data_tries())
        except Exception as exc:
            if "403" in str(exc) or "401" in str(exc):
                raise NotApproved(str(exc))
            print(f"  [{kind} {lawd_cd} {ymd}] 실패: {exc}")
            break
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            raise NotApproved(raw[:120].decode("utf-8", "ignore"))
        code = (root.findtext(".//resultCode") or root.findtext(".//returnReasonCode") or "").strip()
        if code not in ("00", "000", "03"):
            msg = root.findtext(".//resultMsg") or root.findtext(".//returnAuthMsg") or ""
            if code in ("20", "22", "30", "31", "32") or "SERVICE" in msg.upper():
                raise NotApproved(f"{code} {msg}")
            print(f"  [{kind} {lawd_cd} {ymd}] 오류 {code}: {msg}")
            break
        items = root.findall(".//item")
        for it in items:
            if (it.findtext("cdealType") or "").strip():  # 해제된 거래 제외
                continue
            rows.append({
                "kind": kind,
                "name": (it.findtext(name_f) or "").strip() if name_f else "",
                "dong": (it.findtext("umdNm") or "").strip(),
                "jibun": (it.findtext("jibun") or "").strip(),
                "area": to_float(it.findtext(area_f)),
                "land": to_float(it.findtext("plottageAr")),  # 단독·다가구 대지면적
                "price": to_int(it.findtext("dealAmount")),  # 만원
                "floor": to_int(it.findtext("floor")),
                "built": to_int(it.findtext("buildYear")),
                "sub": (it.findtext(sub_f) or "").strip() if sub_f else "",
                "date": f"{it.findtext('dealYear')}-{to_int(it.findtext('dealMonth')):02d}-{to_int(it.findtext('dealDay')):02d}",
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


def summarize_complexes(region: str, rows: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["kind"], r["dong"], r["name"], r["jibun"]), []).append(r)
    out = []
    for (kind, dong, name, jibun), trades in groups.items():
        trades.sort(key=lambda t: t["date"], reverse=True)
        bands: dict[str, list[dict]] = {}
        for t in trades:
            bands.setdefault(area_band(t["area"]), []).append(t)
        stats = []
        for band, ts in bands.items():
            prices = [t["price"] for t in ts]
            pp = [t["price"] / (t["area"] / PYEONG) for t in ts if t["area"]]
            stats.append({
                "band": band, "count": len(ts), "median": int(statistics.median(prices)),
                "min": min(prices), "max": max(prices),
                "perPyeong": int(statistics.median(pp)) if pp else 0,
                "area": round(statistics.median([t["area"] for t in ts]), 1),
            })
        stats.sort(key=lambda b: -b["count"])
        out.append({
            "type": kind, "region": region, "dong": dong, "apt": name, "jibun": jibun,
            "built": trades[0]["built"], "count": len(trades), "bands": stats,
            "recent": [{k: t[k] for k in ("date", "area", "floor", "price")} for t in trades[:8]],
        })
    return out


DAGAGU_DONG: dict = {}  # "지역|동" (동 "*" = 지역 전체) → 다가구(원룸건물) 매매 통계


def summarize_dagagu(region: str, rows: list[dict]) -> None:
    """다가구 건물 전체 매매: 동별 거래가·연면적 평당가·대지 평당가 중간값."""
    dg = [r for r in rows if r.get("sub") == "다가구" and r["price"]]
    groups: dict[str, list[dict]] = {"*": dg}
    for r in dg:
        groups.setdefault(r["dong"], []).append(r)
    for dong, ts in groups.items():
        if not ts:
            continue
        pb = [t["price"] / (t["area"] / PYEONG) for t in ts if t["area"]]
        pl = [t["price"] / (t["land"] / PYEONG) for t in ts if t.get("land")]
        DAGAGU_DONG[f"{region}|{dong}"] = {
            "n": len(ts), "price": int(statistics.median([t["price"] for t in ts])),
            "area": round(statistics.median([t["area"] for t in ts if t["area"]] or [0]), 1),
            "land": round(statistics.median([t["land"] for t in ts if t.get("land")] or [0]), 1),
            "perBldg": int(statistics.median(pb)) if pb else 0, "perLand": int(statistics.median(pl)) if pl else 0,
            "built": int(statistics.median([t["built"] for t in ts if t["built"]] or [0])),
        }


def summarize_dongs(region: str, rows: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault((r["kind"], r["dong"]), []).append(r)
    out = []
    for (kind, dong), ts in groups.items():
        pp = [t["price"] / (t["area"] / PYEONG) for t in ts if t["area"]]
        subs: dict[str, int] = {}
        for t in ts:
            if t["sub"]:
                subs[t["sub"]] = subs.get(t["sub"], 0) + 1
        out.append({
            "type": kind, "region": region, "dong": dong, "count": len(ts),
            "medianPrice": int(statistics.median([t["price"] for t in ts])),
            "perPyeong": int(statistics.median(pp)) if pp else 0,
            "subs": sorted(subs, key=lambda k: -subs[k])[:3],
        })
    out.sort(key=lambda d: -d["count"])
    return out


# ---------------------------------------------------------------- 좌표
GEO_CACHE: dict = {}
GEO_BUDGET = [CONFIG.get("geocodeBudgetPerRun", 900)]


def geocode(query: str):
    if query in GEO_CACHE:
        return GEO_CACHE[query]
    if GEO_BUDGET[0] <= 0:
        return None
    GEO_BUDGET[0] -= 1
    time.sleep(1.1)  # Nominatim 이용 규칙: 초당 1회 이하
    try:
        raw = http_get("https://nominatim.openstreetmap.org/search", {
            "q": query, "format": "json", "limit": 1, "countrycodes": "kr",
        }, timeout=20, tries=2)
        hits = json.loads(raw)
        GEO_CACHE[query] = [float(hits[0]["lat"]), float(hits[0]["lon"])] if hits else None
    except Exception as exc:
        print(f"  좌표 실패 {query}: {exc}")
        return None
    return GEO_CACHE[query]


def jitter(base, key: str):
    h = sum(ord(ch) for ch in key)
    return base[0] + ((h % 21) - 10) * 0.0006, base[1] + (((h // 21) % 21) - 10) * 0.0007


def attach_coords(complexes: list[dict], geo_names: dict) -> None:
    """동 중심 좌표로 전부 표시한 뒤, 남는 횟수로 거래 많은 단지부터 정확 위치를 채움."""
    for c in complexes:
        geocode(f"{geo_names[c['region']]} {c['dong']}")
    for c in sorted(complexes, key=lambda x: -x["count"]):
        city = geo_names[c["region"]]
        exact = geocode(f"{city} {c['dong']} {c['apt']}") if c["apt"] else None
        dong = GEO_CACHE.get(f"{city} {c['dong']}")
        if exact:
            c["lat"], c["lng"], c["approx"] = exact[0], exact[1], False
        elif dong:
            c["lat"], c["lng"] = jitter(dong, c["apt"] + c["type"])
            c["approx"] = True
        else:
            c["lat"] = c["lng"] = None


# ================================================================ 2. 법원경매
COURT_BASE = "https://www.courtauction.go.kr"
SEARCH_KEYS = (
    "rletDspslSpcCondCd", "bidDvsCd", "mvprpRletDvsCd", "cortAuctnSrchCondCd",
    "rprsAdongSdCd", "rprsAdongSggCd", "rprsAdongEmdCd", "rdnmSdCd", "rdnmSggCd", "rdnmNo",
    "mvprpDspslPlcAdongSdCd", "mvprpDspslPlcAdongSggCd", "mvprpDspslPlcAdongEmdCd",
    "rdDspslPlcAdongSdCd", "rdDspslPlcAdongSggCd", "rdDspslPlcAdongEmdCd",
    "cortOfcCd", "jdbnCd", "execrOfcDvsCd",
    "lclDspslGdsLstUsgCd", "mclDspslGdsLstUsgCd", "sclDspslGdsLstUsgCd", "cortAuctnMbrsId",
    "aeeEvlAmtMin", "aeeEvlAmtMax", "rletLwsDspslPrcMin", "rletLwsDspslPrcMax",
    "mvprpLwsDspslPrcMin", "mvprpLwsDspslPrcMax", "lwsDspslPrcRateMin", "lwsDspslPrcRateMax",
    "flbdNcntMin", "flbdNcntMax", "objctArDtsMin", "objctArDtsMax",
    "mvprpArtclKndCd", "mvprpArtclNm", "mvprpAtchmPlcTypCd", "notifyLoc",
    "lafjOrderBy", "pgmId", "csNo", "cortStDvs", "statNum", "bidBgngYmd", "bidEndYmd",
)
SCLS_TYPE = {"20101": "단독", "20102": "단독", "20103": "단독", "20104": "아파트",
             "20105": "연립", "20106": "다세대", "20107": "다세대", "20108": "다세대", "20110": "오피스텔"}
SCLS_PREFIX = [("101", "토지"), ("211", "상가"), ("212", "상가"), ("221", "공장")]
RISK_WORDS = [  # (표시명, 찾을 단어들, 가중치) — 화면 체크리스트와 같은 가중치
    ("선순위 임차인·인수 권리", ["대항력", "인수", "선순위", "전세사기", "임차권등기"], 35),
    ("유치권", ["유치권"], 20),
    ("법정지상권", ["법정지상권"], 20),
    ("지분 매각", ["지분"], 15),
    ("대지권 미등기·토지별도등기", ["대지권미등기", "대지권 미등기", "토지별도등기", "대지권없음"], 10),
    ("재매각", ["재매각"], 10),
    ("분묘기지권", ["분묘"], 10),
    ("위반건축물", ["위반건축물"], 5),
    ("농지취득자격증명 필요", ["농지취득자격증명"], 5),
]


class CourtSession:
    def __init__(self):
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.calls = 0
        self.max_calls = CONFIG.get("courtMaxCallsPerRun", 120)

    def warm(self):
        """세션 쿠키 받기. 실패해도 검색은 시도해 보고, 상태 코드를 기록으로 남김."""
        for path in ("/pgj/index.on", "/"):
            req = urllib.request.Request(COURT_BASE + path, headers={
                "User-Agent": BROWSER_UA, "Accept-Language": "ko-KR,ko;q=0.9",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"})
            try:
                with self.opener.open(req, timeout=30) as r:
                    r.read()
                    print(f"  법원경매 접속 {path}: {r.status}")
                    return
            except urllib.error.HTTPError as exc:
                text = re.sub(r"<[^>]+>|\s+", " ", exc.read().decode("utf-8", "ignore"))
                print(f"  법원경매 접속 {path}: HTTP {exc.code} {text[:300]}")
            except Exception as exc:
                print(f"  법원경매 접속 {path}: {exc}")

    def search(self, page: int, sido: str, sgg: str) -> dict:
        if self.calls >= self.max_calls:
            raise RuntimeError("하루 요청 한도 도달")
        self.calls += 1
        time.sleep(random.uniform(3, 6))  # 사이트에 부담을 주지 않도록 천천히
        cond = {k: "" for k in SEARCH_KEYS}
        cond.update({"cortAuctnSrchCondCd": "0004601", "notifyLoc": "Y", "pgmId": "PGJ151M01",
                     "rprsAdongSdCd": sido, "rprsAdongSggCd": sgg})
        body = json.dumps({
            "dma_pageInfo": {"pageNo": str(page), "pageSize": "40", "bfPageNo": "", "startRowNo": "",
                             "totalCnt": "", "totalYn": "Y" if page == 1 else "N"},
            "dma_srchGdsDtlSrchInfo": cond,
        }).encode()
        req = urllib.request.Request(f"{COURT_BASE}/pgj/pgjsearch/searchControllerMain.on", data=body, headers={
            "User-Agent": BROWSER_UA, "Accept-Language": "ko-KR,ko;q=0.9",
            "Content-Type": "application/json;charset=UTF-8", "Accept": "application/json, text/plain, */*",
            "Referer": f"{COURT_BASE}/pgj/index.on", "Origin": COURT_BASE, "X-Requested-With": "XMLHttpRequest",
        })
        with self.opener.open(req, timeout=30) as r:
            data = json.loads(r.read().decode("utf-8"))
        if not isinstance(data.get("data"), dict) or "dlt_srchResult" not in data["data"]:
            raise RuntimeError(f"응답 형식이 다름(차단 의심): {str(data)[:150]}")
        return data["data"]


_TRANSFORMER = []


def katec_to_wgs84(x, y):
    if not x or not y:
        return None
    if not _TRANSFORMER:
        try:
            from pyproj import Transformer
            _TRANSFORMER.append(Transformer.from_crs(
                "+proj=tmerc +lat_0=38 +lon_0=128 +k=0.9999 +x_0=400000 +y_0=600000 +ellps=bessel "
                "+units=m +towgs84=-115.80,474.99,674.11,1.16,-2.31,-1.63,6.43", "EPSG:4326", always_xy=True))
        except Exception:
            _TRANSFORMER.append(None)
    if not _TRANSFORMER[0]:
        return None
    try:
        lon, lat = _TRANSFORMER[0].transform(float(x), float(y))
    except Exception:
        return None
    return [round(lat, 6), round(lon, 6)] if 33 < lat < 39 and 124 < lon < 132 else None


def classify(scls: str, usg: str) -> str:
    if "다가구" in (usg or ""):  # 원룸건물 — 법원 분류가 토지·단독으로 섞여 와서 용도로 먼저 구분
        return "다가구"
    s = (scls or "").strip()
    if s in SCLS_TYPE:
        return SCLS_TYPE[s]
    for p, t in SCLS_PREFIX:
        if s.startswith(p):
            return t
    usg = usg or ""
    if any(w in usg for w in ("다세대", "연립", "빌라")) and not any(w in usg for w in ("근린", "상가", "공장", "토지")):
        return "다세대"
    for word, t in [("아파트형공장", "상가"), ("아파트", "아파트"), ("오피스텔", "오피스텔"), ("다세대", "다세대"),
                    ("연립", "연립"), ("단독", "단독"), ("다가구", "단독"), ("근린", "상가"), ("상가", "상가"),
                    ("토지", "토지"), ("대지", "토지"), ("임야", "토지"), ("공장", "공장")]:
        if word in usg and "," not in usg:
            return t
    return "기타"


def court_rows(sess: CourtSession, lawd: str) -> list[dict]:
    """시군구 필터 형식을 몰라 5자리 → 3자리 순서로 시도하고, 응답 코드로 맞는지 확인."""
    sido = lawd[:2]
    for sgg in (lawd[2:], lawd):  # 실제 확인 결과 3자리 형식이 맞음
        try:
            first = sess.search(1, sido, sgg)
        except Exception as exc:
            print(f"  경매 {lawd}({sgg}) 실패: {exc}")
            continue
        rows = first.get("dlt_srchResult") or []
        total = to_int((first.get("dma_pageInfo") or {}).get("totalCnt"))
        if rows and all(str(r.get("srchHjguSiguCd", "")).startswith(lawd) for r in rows):
            print(f"  경매 {lawd}: 시군구 코드 형식 '{sgg}' 사용, 총 {total}건")
            for page in range(2, min((total + 39) // 40, CONFIG.get("courtMaxPagesPerRegion", 15)) + 1):
                rows += sess.search(page, sido, sgg).get("dlt_srchResult") or []
            return rows
        print(f"  경매 {lawd}({sgg}): {total}건, 지역 불일치 → 다른 형식 시도")
    return []


LAND_WORDS = ("대지", "토지", "대 ", "전 ", "답 ", "임야", "잡종지")


def split_areas(txt: str) -> tuple[float, float]:
    """법원 면적 글자에서 대지면적·건물면적(층별 합계)을 대략 분리."""
    land = bldg = 0.0
    for m in re.finditer(r"([\d,.]+)\s*㎡", txt or ""):
        v = to_float(m.group(1).replace(",", ""))
        before = (txt[max(0, m.start() - 14):m.start()])
        if any(w in before for w in LAND_WORDS) and not land:
            land = v
        elif re.search(r"건물|층|주택|근린|다가구|원룸|지하|옥탑", before):
            bldg += v
    nums = re.findall(r"([\d,.]+)\s*㎡", txt or "")
    if not land and not bldg and len(nums) == 1:  # 이름표 없이 숫자 하나면 토지(대지) 면적
        land = to_float(nums[0].replace(",", ""))
    return land, round(bldg, 2)


def build_auction_item(r: dict, region: str) -> dict:
    area = 0.0
    m = re.search(r"([\d.]+)\s*㎡", f"{r.get('areaList', '')} {r.get('pjbBuldList', '')}")
    if m:
        area = to_float(m.group(1))
    appraisal = to_int(r.get("gamevalAmt")) / 10000
    minimum = (to_int(r.get("notifyMinmaePrice1")) or to_int(r.get("minmaePrice"))) / 10000
    note = " ".join(str(r.get(k, "") or "") for k in ("mulBigo", "maejibun"))
    # "인수되는 권리 없음"처럼 부정 문장은 위험 신호에서 뺌
    # ("알 수 없음"은 부정이 아니라 불확실, 괄호 안 "(공유자우선매수권 없음)"은 앞 글의 부정이 아니므로 그대로 위험으로 봄)
    clauses = [c for c in re.split(r"[,.\n/;()]", note) if not re.search(r"(?<!알 수 )(?<!알수 )(?<!알 수)(?<!알수)(?:없음|없다|없는)|해당\s*없", c)]
    risks = [(n, w) for n, words, w in RISK_WORDS if any(x in c for c in clauses for x in words)]
    if "다가구" in (r.get("dspslUsgNm") or ""):
        risks.append(("원룸건물: 임차인 여러 명 — 대항력·보증금 인수 꼭 확인", 15))
    fails = to_int(r.get("yuchalCnt"))
    rate = (minimum / appraisal) if appraisal else 1
    item_type = classify(r.get("sclsUtilCd", ""), r.get("dspslUsgNm", ""))
    # 주거용이 감정가 절반 밑으로 떨어졌으면 대항력 있는 임차인 보증금 인수인 경우가 많음
    # (예: 2025타경42505 안성 동광아파트 — 비고는 비었지만 임차인 보증금 1.8억 인수)
    if item_type in ("아파트", "연립", "다세대", "오피스텔", "단독", "다가구") and rate < 0.5:
        risks.append(("최저가 50% 미만 — 임차인 보증금 인수 의심", 35))
    if fails >= 5:  # 유찰이 너무 많으면 비고에 안 나온 인수 권리·하자가 있는 경우가 많음
        risks.append(("유찰 과다 (숨은 하자 의심)", 25))
    elif fails >= 3:
        risks.append(("유찰 3회 이상", 5))
    return {
        "case": r.get("srnSaNo", ""), "court": r.get("jiwonNm", ""), "itemNo": str(r.get("maemulSer", "") or ""),
        "boCd": r.get("boCd", ""), "saNo": r.get("saNo", ""),
        "type": classify(r.get("sclsUtilCd", ""), r.get("dspslUsgNm", "")), "usage": r.get("dspslUsgNm", ""),
        "region": region, "dong": r.get("hjguDong", ""), "building": r.get("buldNm", ""),
        "address": r.get("printSt") or r.get("convAddr", ""), "area": area,
        "areaText": re.sub(r"\s+", " ", f"{r.get('areaList', '')} {r.get('pjbBuldList', '')}").strip()[:200],
        "appraisal": round(appraisal), "minPrice": round(minimum), "fails": fails,
        "rate": round(minimum / appraisal, 3) if appraisal else 0,
        "saleDate": str(r.get("maeGiil", "") or ""), "note": str(r.get("mulBigo", "") or "")[:300],
        "risks": [n for n, _ in risks],
        "riskScore": min(100, sum(w for _, w in risks)),
        "coord": katec_to_wgs84(r.get("xCordi"), r.get("yCordi")),
    }


def norm(s: str) -> str:
    return re.sub(r"[\s()（）\-·.]|아파트|APT|apt|단지|\d+차", "", s or "")


GENERIC_NAME = re.compile(r"^(?:제?\d+동|[가-하]동|[A-Za-z]동|\d+)$")  # "제1동"처럼 어느 건물에나 붙는 이름


def _phase(s: str) -> set:
    """단지 이름 속 차수·번호: '부영2'·'평택용이2차푸르지오' → {'2'} (없으면 빈 집합)."""
    s = re.sub(r"[\s()（）]", "", s or "")
    return set(re.findall(r"(\d+)차", s)) or set(re.findall(r"(\d+)(?:단지|차)?$", re.sub(r"아파트$", "", s)))


def pick_complex(item: dict, same: list[dict]) -> dict | None:
    """경매 물건과 같은 단지 고르기: ① 지번이 같은 건물(이름도 비슷하면 우선) ② 이름이 같은 단지 ③ 이름이 포함되는 단지.
    차수가 다르거나(2차↔3차) '제1동' 같은 흔한 이름은 같은 단지로 보지 않음."""
    b = norm(item.get("building", ""))
    named = []
    if b and not GENERIC_NAME.match(b):
        named = [c for c in same if norm(c["apt"]) and not GENERIC_NAME.match(norm(c["apt"]))
                 and (norm(c["apt"]) in b or b in norm(c["apt"]))]
    addr = " " + re.sub(r"[(),]", " ", item.get("address", "")) + " "
    lot = [c for c in same if c.get("jibun") and f" {c['jibun']} " in addr]
    if lot:
        return next((c for c in lot if c in named), lot[0])
    p = _phase(item.get("building", ""))
    named = [c for c in named if not (p and _phase(c["apt"]) and p != _phase(c["apt"]))]
    return next((c for c in named if norm(c["apt"]) == b), named[0] if named else None)


def match_market(item: dict, complexes: list[dict]) -> None:
    """시세 추정 순서: ① 같은 동·비슷한 이름 단지 ② 같은 지번 건물 ③ (빌라·오피스텔) 같은 동 평당가 중간값."""
    kind_map = {"아파트": "아파트", "연립": "연립다세대", "다세대": "연립다세대", "오피스텔": "오피스텔"}
    kind = kind_map.get(item["type"])
    for k in ("market", "marketFrom", "profit", "roi", "roe", "jeonse", "wolDep", "wolRent", "rentFrom", "marketApprox", "roomDep", "roomRent", "roomFrom"):
        item.pop(k, None)
    item["market"] = None
    if "지분 매각" in item.get("risks", []):  # 지분만 파는 물건에 집 전체 시세를 붙이면 수익률이 터무니없이 크게 나옴
        return
    if item["type"] == "다가구":
        rd = RENT_DONG.get("|".join(("단독다가구", item["region"], item["dong"], "원룸")))
        if rd and rd["wn"] >= 2:
            item.update({"roomDep": rd["wolDep"], "roomRent": rd["wolRent"], "roomFrom": f"{item['dong']} 원룸 월세 {rd['wn']}건 중간값"})
        d = DAGAGU_DONG.get(f"{item['region']}|{item['dong']}")
        where = item["dong"]
        if not d or d["n"] < 3:
            d, where = DAGAGU_DONG.get(f"{item['region']}|*"), item["region"]
        if not d:
            return
        land, bldg = split_areas(item.get("areaText", ""))
        ests = []
        if bldg and d["perBldg"]:
            ests.append(d["perBldg"] * bldg / PYEONG)
        if land and d["perLand"]:
            ests.append(d["perLand"] * land / PYEONG)
        item.update({"landArea": land, "bldgArea": bldg,
                     "dagaguRef": {"where": where, "n": d["n"], "price": d["price"], "area": d["area"], "land": d["land"],
                                   "perBldg": d["perBldg"], "perLand": d["perLand"], "built": d["built"]}})
        est = sum(ests) / len(ests) if ests else 0
        # 동네 평균 다가구와 너무 다르면(신축·상가주택·대형 등) 추정하지 않음 — 감정가 대비 0.6~1.6배만 인정
        if est and item["appraisal"] and not (0.6 <= est / item["appraisal"] <= 1.6):
            item["dagaguRef"]["skipped"] = round(est)
            est = 0
        if est:
            item.update({"market": round(est), "marketApprox": True,
                         "marketFrom": f"{where} 다가구 거래 {d['n']}건 평당가 × " + ("대지·건물 면적" if len(ests) == 2 else "건물 면적" if bldg else "대지 면적") + " 추정"})
        return
    if not kind or not item["minPrice"]:
        return
    same = [c for c in complexes if c["type"] == kind and c["region"] == item["region"] and c["dong"] == item["dong"]]
    best = pick_complex(item, same)
    area = item["area"]
    rent = None
    if best:
        if area:
            band = min(best["bands"], key=lambda x: abs(x["area"] - area))
            market = band["median"] if abs(band["area"] - area) <= 5 else band["perPyeong"] * area / PYEONG
        else:
            band = best["bands"][0]
            market = band["median"]
        src = f"{best['apt']} {band['band']} 실거래 {band['count']}건"
        if best.get("rents"):
            rent = min(best["rents"], key=lambda x: abs(x["area"] - (area or band["area"])))
            if abs(rent["area"] - (area or band["area"])) > 8:
                rent = None
            if rent:
                rent = dict(rent, src=f"{best['apt']} {rent['band']} 전세 {rent['jn']}건·월세 {rent['wn']}건")
    elif kind != "아파트" and area:
        # 빌라·오피스텔은 같은 건물 거래가 드물어 같은 동 평균으로 추정 (참고용)
        band_name = area_band(area)
        pp = [bd["perPyeong"] for c in same for bd in c["bands"] for _ in range(bd["count"]) if bd["perPyeong"]]
        if len(pp) < 3:
            return
        market = statistics.median(pp) * area / PYEONG
        src = f"{item['dong']} {kind} 평당 중간값 {len(pp)}건 기준 추정"
        item["marketApprox"] = True
        rd = RENT_DONG.get("|".join((kind, item["region"], item["dong"], band_name)))
        if rd and rd["jn"] + rd["wn"] >= 3:
            rent = dict(rd, src=f"{item['dong']} {kind} {band_name} 전세 {rd['jn']}건·월세 {rd['wn']}건 기준 추정")
    else:
        return
    if rent and (rent.get("jeonse") or rent.get("wolRent")):
        item.update({"jeonse": rent.get("jeonse") and round(rent["jeonse"]), "wolDep": rent.get("wolDep") and round(rent["wolDep"]),
                     "wolRent": rent.get("wolRent") and round(rent["wolRent"]), "rentFrom": rent["src"]})
    bid = item["minPrice"]
    tax_rate = 0.011 if bid <= 60000 else 0.022 if bid <= 90000 else 0.033
    loan = bid * 0.7
    cost = bid * (1 + tax_rate + 0.005) + 300 + 500 + loan * 0.045  # 취득세·법무비·명도·수리·1년 이자
    profit = market * (1 - 0.005) - cost
    item.update({
        "market": round(market), "marketFrom": src,
        "profit": round(profit), "roi": round(profit / cost, 3),
        "roe": round(profit / (cost - loan), 3) if cost > loan else None,
    })


def fetch_court(complexes: list[dict], geo_names: dict) -> list[dict] | None:
    sess = CourtSession()
    sess.warm()
    try:
        sess.search(1, "41", "")  # 접속 확인용 한 번
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "ignore")
        text = re.sub(r"<[^>]+>|\s+", " ", body)
        print(f"법원경매 검색 불가: HTTP {exc.code} {text[:300]}")
        return None
    except Exception as exc:
        print(f"법원경매 검색 불가: {exc}")
        return None
    items = []
    for region in CONFIG["regions"]:
        for lawd in region["lawdCd"]:
            try:
                rows = court_rows(sess, lawd)
            except Exception as exc:
                print(f"  경매 {lawd} 중단: {exc}")
                rows = []
            items += [build_auction_item(r, region["name"]) for r in rows]
    seen, uniq = set(), []
    for it in items:
        key = (it["court"], it["case"], it["itemNo"])
        if key not in seen:
            seen.add(key)
            uniq.append(it)
    for it in uniq:
        match_market(it, complexes)
        if not it["coord"]:
            q = f"{geo_names[it['region']]} {it['dong']}"
            base = GEO_CACHE.get(q) or geocode(q)
            if base:
                it["coord"] = list(jitter(base, it["case"] + it["itemNo"]))
                it["approx"] = True
    print(f"법원경매: {len(uniq)}건 (요청 {sess.calls}회)")
    return uniq


# ================================================================ 2-1. 낙찰 사례 (지난 목록에서 사라진 물건의 매각가 확인)
SOLD_KEEP_DAYS = 400
SOLD_MAX_CALLS = CONFIG.get("soldMaxCallsPerRun", 40)


def _sa_no(case: str) -> str:
    """'2021타경48831' → '20210130048831' (법원 내부 사건번호)."""
    m = re.match(r"(\d{4})타경(\d+)$", case or "")
    return f"{m.group(1)}0130{int(m.group(2)):06d}" if m else ""


def _case_detail(sess: "CourtSession", court_cd: str, sa_no: str) -> dict:
    sess.calls += 1
    time.sleep(random.uniform(3, 6))
    body = json.dumps({"dma_srchCsDtlInf": {"cortOfcCd": court_cd, "csNo": sa_no}}).encode()
    req = urllib.request.Request(f"{COURT_BASE}/pgj/pgj15A/selectAuctnCsSrchRslt.on", data=body, headers={
        "User-Agent": BROWSER_UA, "Accept-Language": "ko-KR,ko;q=0.9",
        "Content-Type": "application/json;charset=UTF-8", "Accept": "application/json, text/plain, */*",
        "Referer": f"{COURT_BASE}/pgj/index.on", "Origin": COURT_BASE, "X-Requested-With": "XMLHttpRequest",
    })
    with sess.opener.open(req, timeout=30) as r:
        data = json.loads(r.read().decode("utf-8")).get("data") or {}
    if data.get("ipcheck") is False:
        raise RuntimeError("법원경매 접속 차단(ipcheck)")
    return data


def _court_codes(sess: "CourtSession") -> dict:
    sess.calls += 1
    time.sleep(random.uniform(3, 5))
    req = urllib.request.Request(f"{COURT_BASE}/pgj/pgjComm/selectCortOfcCdLst.on", data=b"{}", headers={
        "User-Agent": BROWSER_UA, "Content-Type": "application/json;charset=UTF-8",
        "Accept": "application/json, text/plain, */*", "Referer": f"{COURT_BASE}/pgj/index.on",
        "Origin": COURT_BASE, "X-Requested-With": "XMLHttpRequest"})
    with sess.opener.open(req, timeout=30) as r:
        rows = (json.loads(r.read().decode("utf-8")).get("data") or {}).get("result") or []
    out = {}
    for x in rows:
        for nm in (x.get("cortSptNm"), x.get("cortOfcNm")):
            if nm:
                out[nm] = x["cortOfcCd"]
                out[nm.split()[-1]] = x["cortOfcCd"]
    return out


ENDED_DAYS = 7  # 매각기일이 지난 물건을 낙찰가와 함께 목록에 남겨 두는 기간


def build_ended(prev_items: list[dict], new_items: list[dict], prev_ended: list[dict]) -> list[dict]:
    """매각기일이 지나 목록에서 빠진 물건을 7일간 '종료된 경매'로 보관하고, 확인된 낙찰가를 붙임."""
    key = lambda it: f"{it.get('court')}|{it.get('case')}|{it.get('itemNo')}"
    new_keys = {key(x) for x in new_items}
    today_s = today().strftime("%Y%m%d")
    cut = (today() - timedelta(days=ENDED_DAYS)).strftime("%Y%m%d")
    sold = {key(x): x for x in load_json(DATA_DIR / "sold.json", {}).get("items", [])}
    pool = {key(x): x for x in prev_ended}
    for it in prev_items:
        if key(it) not in new_keys and (it.get("saleDate") or "99999999") < today_s:
            pool.setdefault(key(it), it)
    out = []
    for k, it in pool.items():
        if k in new_keys or (it.get("saleDate") or "0") < cut:
            continue
        e = dict(it, ended=True)
        if k in sold:
            e.update(soldPrice=sold[k].get("price"), soldRate=sold[k].get("rate"))
        out.append(e)
    return sorted(out, key=lambda x: x.get("saleDate") or "", reverse=True)


def _save_ended(prev: list[dict], auction: list[dict], prev_ended: list[dict]) -> None:
    try:
        data = load_json(DATA_DIR / "auction.json", {})
        data["ended"] = build_ended(prev, auction, prev_ended)
        save_json("auction.json", data)
        print(f"종료된 경매(최근 {ENDED_DAYS}일): {len(data['ended'])}건, 낙찰가 확인 {sum(1 for x in data['ended'] if x.get('soldPrice'))}건")
    except Exception as exc:  # noqa: BLE001
        print(f"종료된 경매 정리 실패(건너뜀): {exc}")


def _safe_sold(old_items: list[dict], new_items: list[dict]) -> None:
    """낙찰 결과 수집이 실패해도 나머지 업데이트는 계속되게."""
    try:
        collect_sold(old_items, new_items)
    except Exception as exc:
        print(f"낙찰 결과 수집 실패(건너뜀): {exc}")


def collect_sold(old_items: list[dict], new_items: list[dict]) -> None:
    """매각기일이 지났는데 새 목록에서 빠진 물건 = 낙찰(또는 취하) 후보 → 사건 조회로 매각가 확인."""
    path = DATA_DIR / "sold.json"
    db = load_json(path, {"items": [], "pending": [], "checked": []})
    today_s = today().strftime("%Y%m%d")
    key = lambda it: f"{it.get('court')}|{it.get('case')}|{it.get('itemNo')}"
    new_keys = {key(it) for it in new_items}
    done = {key(x) for x in db["items"]} | set(db.get("checked", []))
    pend = {key(x): x for x in db.get("pending", [])}
    for it in old_items:
        k = key(it)
        if it.get("saleDate", "99999999") < today_s and k not in new_keys and k not in done:
            pend.setdefault(k, {f: it.get(f) for f in ("court", "case", "itemNo", "boCd", "saNo", "type", "usage", "region",
                                                         "dong", "building", "area", "appraisal", "minPrice", "fails",
                                                         "saleDate", "market")})
    # 오래된 후보(40일 넘게 확인 못 함)는 버림
    limit = (today() - timedelta(days=40)).strftime("%Y%m%d")
    pend = {k: v for k, v in pend.items() if (v.get("saleDate") or "0") >= limit}
    # 주거용 먼저
    order = sorted(pend.values(), key=lambda v: (v.get("type") not in ("아파트", "다세대", "연립", "오피스텔", "단독"), v.get("saleDate", "")))
    print(f"낙찰 확인 후보 {len(order)}건")
    sess, codes = None, {}
    for v in order:
        if sess is None:
            sess = CourtSession(); sess.warm()
            try:
                codes = _court_codes(sess)
            except Exception as exc:
                print(f"  법원 코드 실패: {exc}")
        if sess.calls >= SOLD_MAX_CALLS:
            break
        court_cd = v.get("boCd") or codes.get(v.get("court", ""), "")
        sa_no = v.get("saNo") or _sa_no(v.get("case", ""))
        if not court_cd or not sa_no:
            db.setdefault("checked", []).append(key(v)); pend.pop(key(v), None)
            continue
        try:
            d = _case_detail(sess, court_cd, sa_no)
        except Exception as exc:
            print(f"  {v['case']} 조회 실패: {exc}")
            if "차단" in str(exc):
                break
            continue
        gds = [g for g in d.get("dlt_dspslGdsDspslObjctLst") or [] if str(g.get("dspslGdsSeq")) == str(v.get("itemNo") or "1")]
        g = gds[0] if gds else {}
        amt = to_int(g.get("dspslAmt"))
        pend.pop(key(v), None)
        if amt > 0:
            price = round(amt / 10000)
            ap = v.get("appraisal") or round(to_int(g.get("aeeEvlAmt")) / 10000)
            rec = dict(v, price=price, rate=round(price / ap, 3) if ap else None, soldDate=str(v.get("saleDate") or g.get("dspslDxdyYmd") or ""))
            rec.pop("boCd", None); rec.pop("saNo", None)
            db["items"].append(rec)
            print(f"  낙찰 {v['case']} {v.get('type')} 감정 {ap} → {price}만 ({rec['rate']})")
        else:
            db.setdefault("checked", []).append(key(v))  # 취하·변경·미납 등
    cut = (today() - timedelta(days=SOLD_KEEP_DAYS)).strftime("%Y%m%d")
    db["items"] = [x for x in db["items"] if (x.get("soldDate") or x.get("saleDate") or "0") >= cut]
    db["checked"] = db.get("checked", [])[-3000:]
    db["pending"] = list(pend.values())
    db["updated"] = today().isoformat()
    save_json("sold.json", db)
    print(f"낙찰 사례 누적 {len(db['items'])}건 (확인 대기 {len(db['pending'])}건, 요청 {sess.calls if sess else 0}회)")


# ================================================================ 2-2. 자동 권리분석 (매각물건명세서 요지 + 현황조사서)
RIGHTS_TYPES = {"아파트": 0, "오피스텔": 1, "다세대": 1, "연립": 1, "다가구": 2, "단독": 3}
RIGHTS_MAX_CALLS = CONFIG.get("rightsMaxCallsPerRun", 200)
RIGHTS_REFRESH_DAYS = 20


def _court_post(sess: "CourtSession", path: str, body: dict) -> dict:
    sess.calls += 1
    time.sleep(random.uniform(3, 5))
    req = urllib.request.Request(f"{COURT_BASE}{path}", data=json.dumps(body).encode(), headers={
        "User-Agent": BROWSER_UA, "Accept-Language": "ko-KR,ko;q=0.9",
        "Content-Type": "application/json;charset=UTF-8", "Accept": "application/json, text/plain, */*",
        "Referer": f"{COURT_BASE}/pgj/index.on", "Origin": COURT_BASE, "X-Requested-With": "XMLHttpRequest"})
    with sess.opener.open(req, timeout=30) as r:
        raw = r.read().decode("utf-8", "ignore")
    try:
        return json.loads(raw).get("data") or {}
    except ValueError:
        raise RuntimeError("법원경매 응답이 JSON 아님(차단 의심)")


def _sale_slot(dma_result: dict, sale_date: str) -> dict:
    """기일 목록에서 이번 매각기일의 시각·장소 글자를 찾아 둠 (필드 이름을 몰라 넓게 찾음)."""
    out = {}
    for r in dma_result.get("gdsDspslDxdyLst") or []:
        if not isinstance(r, dict) or re.sub(r"\D", "", str(r.get("dxdyYmd") or ""))[:8] != sale_date:
            continue
        for k, v in r.items():
            v = court_rights.clean(v)
            if not v:
                continue
            if re.search(r"Hm$|Tm$|Hhmm|Time", k) and re.fullmatch(r"\d{3,4}", v.replace(":", "")):
                t = v.replace(":", "").zfill(4)
                out["time"] = f"{t[:2]}:{t[2:]}"
            elif re.search(r"Plc|Place|Lctn", k) and len(v) < 60:
                out["place"] = v
    return out


def collect_rights(items: list[dict]) -> None:
    path = DATA_DIR / "rights.json"
    db = load_json(path, {"items": {}})
    store = db.get("items", {})
    today_s = today().strftime("%Y%m%d")
    stale = (today() - timedelta(days=RIGHTS_REFRESH_DAYS)).isoformat()
    key = lambda it: f"{it.get('court')}|{it.get('case')}|{it.get('itemNo') or '1'}"
    todo = []
    for it in items:
        if it.get("type") not in RIGHTS_TYPES or (it.get("saleDate") or "0") < today_s:
            continue
        old = store.get(key(it))
        if old and old.get("fails") == it.get("fails") and (old.get("fetched") or "") >= stale and old.get("detailOk") and old.get("surveyOk"):
            continue
        todo.append(it)
    todo.sort(key=lambda it: (RIGHTS_TYPES[it["type"]], it.get("saleDate") or "9"))
    print(f"권리분석 대상 {len(todo)}건 (이미 분석 {len(store)}건)")
    sess = None
    done = 0
    for it in todo:
        if sess is None:
            sess = CourtSession(); sess.warm()
        if sess.calls + 2 > RIGHTS_MAX_CALLS:
            break
        if over_budget():
            print(f"  시간 한도 {RUN_BUDGET_MIN}분 → 남은 권리분석은 다음 실행에서 이어서 합니다.")
            break
        court_cd = it.get("boCd")
        if not court_cd:
            continue
        detail = survey = None
        slot = {}
        try:
            d = _court_post(sess, "/pgj/pgj15B/selectAuctnCsSrchRslt.on", {"dma_srchGdsDtlSrch": {
                "csNo": it["case"], "cortOfcCd": court_cd, "dspslGdsSeq": str(it.get("itemNo") or "1"), "pgmId": "PGJ151F01"}})
            if d.get("ipcheck") is False:
                raise RuntimeError("법원경매 접속 차단(ipcheck)")
            res = d.get("dma_result")
            if isinstance(res, dict):
                detail = court_rights.parse_detail(res)
                slot = _sale_slot(res, it.get("saleDate") or "")
            # 현황조사서는 같은 세션에서 물건상세를 먼저 불러야 열림
            sv = _court_post(sess, "/pgj/pgj15B/selectCurstExmndc.on", {"dma_srchCurstExmn": {
                "cortOfcCd": court_cd, "csNo": it["case"], "auctnInfOriginDvsCd": "2"}})
            survey = court_rights.parse_survey(sv)
        except Exception as exc:  # noqa: BLE001
            print(f"  {it['case']} 권리 조회 실패: {exc}")
            if "차단" in str(exc):
                break
            if detail is None:
                continue
        rec = court_rights.judge(detail, survey)
        rec.update({"case": it["case"], "court": it.get("court"), "itemNo": it.get("itemNo") or "1",
                    "fails": it.get("fails"), "saleDate": it.get("saleDate"), "fetched": today().isoformat(),
                    "detailOk": bool(detail and detail.get("hasKeys")), "surveyOk": bool(survey and survey.get("ok")),
                    **({"saleTime": slot["time"]} if slot.get("time") else {}),
                    **({"salePlace": slot["place"]} if slot.get("place") else {})})
        store[key(it)] = rec
        done += 1
        print(f"  {it['case']} {it['type']}: {rec['label']}")
        if done % 10 == 0:  # 도중에 끊겨도 여기까지는 남도록
            save_json("rights.json", {"updated": today().isoformat(), "items": store})
    for it in items:  # 이미 분석한 물건도 목록 비고·임차인 날짜로 한 번 더 확인 (법원에 추가 접속 없음)
        if key(it) in store:
            court_rights.recheck(store[key(it)], it.get("note", ""))
    keep = {key(it) for it in items}
    cut = (today() - timedelta(days=60)).isoformat()
    store = {k: v for k, v in store.items() if k in keep or (v.get("fetched") or "") >= cut}
    save_json("rights.json", {"updated": today().isoformat(), "items": store})
    print(f"권리분석: 이번에 {done}건 · 누적 {len(store)}건 (요청 {sess.calls if sess else 0}회)")


def _safe_rights(items: list[dict]) -> None:
    try:
        collect_rights(items)
    except Exception as exc:  # noqa: BLE001
        print(f"권리분석 실패(건너뜀): {exc}")


# ================================================================ 3. 온비드
def fetch_onbid(cltr_type: str, region_filter: bool) -> list[dict]:
    now = today()
    op = CONFIG.get("onbidOperation") or "getPbancList2"
    params = {
        "serviceKey": SERVICE_KEY, "pageNo": 1, "numOfRows": 300, "resultType": "json",
        "cltrTypeCd": cltr_type, "prptDivCd": CONFIG.get("onbidPrptDivCd"),
        "opbdDtStart": now.strftime("%Y%m%d"),
        "opbdDtEnd": (now + timedelta(days=60)).strftime("%Y%m%d"),
    }
    try:
        data = json.loads(http_get(f"https://apis.data.go.kr/B010003/OnbidPbancListSrvc2/{op}", params))
    except Exception as exc:
        print(f"  온비드({cltr_type}) 실패: {exc}")
        return []
    body = data.get("response", data).get("body", {}) if isinstance(data, dict) else {}
    items = body.get("items", [])
    if isinstance(items, dict):
        items = items.get("item", [])
    if isinstance(items, dict):
        items = [items]
    keywords = [r["name"].replace("시", "") for r in CONFIG["regions"]]
    out = []
    for it in items:
        if it.get("dspsMthodCd") not in (None, "0001"):  # 매각만
            continue
        if region_filter and not any(k in json.dumps(it, ensure_ascii=False) for k in keywords):
            continue
        it["cltrType"] = {"0001": "부동산", "0002": "자동차", "0003": "동산"}.get(cltr_type, cltr_type)
        out.append(it)
    print(f"  온비드({cltr_type}): 전체 {len(items)}건 중 {len(out)}건")
    return out


# ================================================================ 실행
def update_court(geo_names: dict) -> list[dict] | None:
    """지난번 시세로 법원경매 목록·낙찰 결과·종료 물건을 새로 받아 바로 저장. 못 받으면 None (이전 자료 유지)."""
    saved = load_json(DATA_DIR / "trades.json", {})
    RENT_DONG.update(saved.get("rentDongs", {}))
    DAGAGU_DONG.update(saved.get("dagaguDongs", {}))
    prev_all = load_json(DATA_DIR / "auction.json", {})
    prev, prev_ended = prev_all.get("items", []), prev_all.get("ended", [])
    auction = fetch_court(saved.get("complexes", []), geo_names)
    if auction:
        save_json("auction.json", {"updated": today().isoformat(), "items": auction, "ended": prev_ended})
        _safe_sold(prev, auction)
        _save_ended(prev, auction, prev_ended)
    return auction


def main() -> int:
    if not SERVICE_KEY:
        print("DATA_GO_KR_KEY 가 없습니다. GitHub Secrets 에 등록했는지 확인하세요.")
        return 1
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    GEO_CACHE.update(load_json(DATA_DIR / "geocache.json", {}))
    geo_names = {r["name"]: r["geoName"] for r in CONFIG["regions"]}

    if os.environ.get("ONLY_IF_STALE") == "true" and load_json(DATA_DIR / "auction.json", {}).get("updated") == today().isoformat():
        print("법원경매가 오늘 이미 갱신됨 → 건너뜀")
        return 0

    # 법원경매를 먼저 받아 저장 (공공데이터 서버가 느린 날에도 경매 목록은 매일 바뀌도록). 시세는 지난번 저장분으로 붙임
    auction = update_court(geo_names)
    if os.environ.get("COURT_ONLY") == "true":  # 법원경매만 빠르게 점검
        if auction:
            _safe_rights(auction)
        return 0
    RENT_DONG.clear()
    DAGAGU_DONG.clear()

    complexes, dongs, status = [], [], {}
    for kind, spec in RTMS.items():
        approved = True
        for region in CONFIG["regions"]:
            rows = []
            try:
                for ymd in recent_months(CONFIG.get("months", 6)):
                    for code in region["lawdCd"]:
                        rows += fetch_rtms(kind, code, ymd)
            except NotApproved as exc:
                print(f"{kind}: 활용신청 안 됨 → 건너뜀 ({str(exc)[:80]})")
                approved = False
                break
            print(f"{kind} {region['name']}: {len(rows)}건")
            if spec[4] == "complex":
                complexes += summarize_complexes(region["name"], rows)
            else:
                dongs += summarize_dongs(region["name"], rows)
                if kind == "단독다가구":
                    summarize_dagagu(region["name"], rows)
        status[kind] = "ok" if approved else "미신청"

    for kind in RENT:
        label = f"전월세({kind})"
        status[label] = "ok"
        for region in CONFIG["regions"]:
            rows = []
            try:
                for ymd in recent_months(CONFIG.get("rentMonths", 4)):
                    for code in region["lawdCd"]:
                        rows += fetch_rent(kind, code, ymd)
            except NotApproved as exc:
                print(f"{label}: 활용신청 안 됨 → 건너뜀 ({str(exc)[:80]})")
                status[label] = "미신청"
                break
            print(f"{label} {region['name']}: {len(rows)}건")
            attach_rents(complexes, region["name"], rows)

    attach_coords(complexes, geo_names)
    save_json("trades.json", {
        "updated": today().isoformat(), "months": CONFIG.get("months", 6),
        "status": status, "complexes": complexes, "dongs": dongs, "rentDongs": RENT_DONG, "dagaguDongs": DAGAGU_DONG,
    })

    # 새로 받은 시세·전월세로 경매 목록을 다시 맞춤
    old = load_json(DATA_DIR / "auction.json", {})
    for it in old.get("items", []):
        if it.get("type") == "기타" or "다가구" in it.get("usage", ""):
            it["type"] = classify("", it.get("usage", ""))
        match_market(it, complexes)
    if old.get("items"):
        save_json("auction.json", old)
    elif not (DATA_DIR / "auction.json").exists():
        save_json("auction.json", {"updated": today().isoformat(), "items": [], "error": True})
    if not auction:
        print("법원경매: 이번에는 새 데이터를 못 받아 이전 목록에 새 시세만 다시 붙였습니다.")

    onbid = fetch_onbid("0001", True) + fetch_onbid("0002", False) + fetch_onbid("0003", False)
    save_json("onbid.json", {"updated": today().isoformat(), "items": onbid})

    (DATA_DIR / "geocache.json").write_text(json.dumps(GEO_CACHE, ensure_ascii=False), encoding="utf-8")
    if auction:  # 오래 걸리는 권리분석은 맨 마지막 (시간이 모자라면 다음 날 이어서)
        _safe_rights(auction)
    print("완료")
    return 0


if __name__ == "__main__":
    sys.exit(main())
