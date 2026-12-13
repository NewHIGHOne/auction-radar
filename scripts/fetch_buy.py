"""구매대행 레이더 데이터.

환율: frankfurter.app(유럽중앙은행) → 막히면 open.er-api.com (1위안·1달러가 몇 원인지)
뉴스: 구글 뉴스 RSS — 구매대행·플랫폼 정책 변경 소식
소싱 후보: 네이버 API HUB 쇼핑 인사이트(쇼핑 클릭 추이) + 검색어 트렌드 — 최근 4주 ÷ 이전 8주
          — GitHub Secrets 에 NAVER_CLIENT_ID / NAVER_CLIENT_SECRET (API HUB 키) 이 있을 때만
결과: docs/data/buy.json
"""
import html
import json
import os
import statistics
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "buy.json"
KST = timezone(timedelta(hours=9))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
NEWS = ["구매대행 정책", "스마트스토어 판매자 정책 변경", "쿠팡 판매자 정책 변경", "관세청 전자상거래 통관", "KC인증 구매대행", "해외직구 규제"]
errors = []


def get(url, params=None, raw=False, tries=3):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    last = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=20) as r:
                body = r.read()
            return body if raw else json.loads(body)
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url[:70]} → {last}")


def clean(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def rates(prev):
    for url in ("https://api.frankfurter.app/latest?from=KRW&to=CNY,USD", "https://open.er-api.com/v6/latest/KRW"):
        try:
            r = get(url)["rates"]
            cny, usd = round(1 / float(r["CNY"]), 2), round(1 / float(r["USD"]), 2)
            if 100 < cny < 400 and 800 < usd < 3000:
                return cny, usd
        except Exception as e:  # noqa: BLE001
            errors.append(f"환율: {e}")
    return prev.get("cny") or 205, prev.get("usd") or 1450


def news():
    out, seen = [], set()
    for q in NEWS:
        try:
            body = get("https://news.google.com/rss/search", {"q": q + " when:60d", "hl": "ko", "gl": "KR", "ceid": "KR:ko"}, raw=True)
            for it in ET.fromstring(body).iter("item"):
                t, src = clean(it.findtext("title")), clean(it.findtext("source"))
                if src and t.endswith(" - " + src):
                    t = t[: -len(src) - 3]
                key = re.sub(r"\s+", "", t)
                if not t or key in seen:
                    continue
                seen.add(key)
                try:
                    ts = datetime.strptime(it.findtext("pubDate"), "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=timezone.utc).astimezone(KST)
                except Exception:  # noqa: BLE001
                    continue
                out.append({"t": t, "d": src, "url": it.findtext("link"), "ts": ts.isoformat(timespec="minutes"), "q": q})
        except Exception as e:  # noqa: BLE001
            errors.append(f"뉴스 {q}: {e}")
    out.sort(key=lambda x: x["ts"], reverse=True)
    return out[:30]


# (한국어 검색어, 중국어 검색어, 판매 카테고리 번호 — 화면의 CATS 순서) — KC·식약처 대상 품목은 뺐습니다
SEEDS = [
    ("접이식 수납박스", "折叠收纳箱", 0), ("옷장 정리함", "衣柜收纳盒", 0), ("압축 이불 정리백", "被子收纳袋", 0),
    ("틈새 수납장", "夹缝收纳柜", 0), ("냉장고 정리용기", "冰箱收纳盒", 0), ("싱크대 하부 선반", "水槽下置物架", 0),
    ("욕실 선반 무타공", "免打孔浴室置物架", 0), ("규조토 발매트", "硅藻泥地垫", 0), ("먼지제거 롤러", "粘毛器", 0),
    ("창문 청소 도구", "擦窗神器", 0), ("빨래 바구니", "脏衣篮", 0), ("신발 정리대", "鞋架", 0),
    ("케이블 정리함", "电线收纳盒", 0), ("서랍 칸막이", "抽屉分隔板", 0), ("문걸이 후크", "门后挂钩", 0),
    ("캠핑 의자", "露营椅", 0), ("캠핑 테이블", "露营桌", 0), ("타프 스크린", "天幕", 0),
    ("등산 스틱", "登山杖", 0), ("방수 가방", "防水包", 1), ("크로스백 여성", "斜挎包女", 1),
    ("여행용 파우치", "旅行收纳包", 1), ("모자 버킷햇", "渔夫帽", 1), ("양말 세트", "袜子", 1),
    ("레깅스", "瑜伽裤", 1), ("슬리퍼 실내화", "拖鞋", 1), ("요가매트", "瑜伽垫", 0),
    ("폼롤러", "泡沫轴", 0), ("밴드 운동기구", "弹力带", 0), ("인테리어 액자", "装饰画", 2),
    ("러그 카페트", "地毯", 2), ("암막 커튼", "遮光窗帘", 2), ("조화 인테리어", "仿真花", 2),
    ("벽선반", "墙上置物架", 2), ("차량용 트렁크 정리함", "后备箱收纳箱", 3), ("차량용 햇빛가리개", "汽车遮阳挡", 3),
    ("차량 시트 커버", "汽车坐垫", 3), ("자전거 거치대", "自行车支架", 3), ("자전거 가방", "自行车包", 3),
    ("강아지 하네스", "狗胸背带", 4), ("고양이 스크래쳐", "猫抓板", 4), ("고양이 숨숨집", "猫窝", 4),
    ("강아지 방석", "狗垫子", 4), ("펫 이동가방", "宠物外出包", 4), ("원예 화분", "花盆", 2),
    ("공구함", "工具箱", 0), ("다용도 작업 장갑", "劳保手套", 0), ("우산 장우산", "长柄雨伞", 1),
]


# 네이버 API HUB (2026.7.31부터 개발자센터 신규 발급 중단·쇼핑 검색 API 종료 → API HUB 의 쇼핑 인사이트로 대체)
HUB = "https://naverapihub.apigw.ntruss.com"
# 판매 카테고리 번호(화면 CATS) → 네이버 쇼핑 대분류 코드
SHOP_CAT = {0: "50000008", 1: "50000000", 2: "50000004", 3: "50000008", 4: "50000008"}
SEED_SHOP = {"캠핑 의자": "50000007", "캠핑 테이블": "50000007", "타프 스크린": "50000007", "등산 스틱": "50000007",
             "요가매트": "50000007", "폼롤러": "50000007", "밴드 운동기구": "50000007", "방수 가방": "50000001",
             "크로스백 여성": "50000001", "여행용 파우치": "50000001", "모자 버킷햇": "50000001", "양말 세트": "50000000",
             "슬리퍼 실내화": "50000001", "우산 장우산": "50000001", "자전거 거치대": "50000007", "자전거 가방": "50000007"}


def hub(path, body):
    req = urllib.request.Request(HUB + path, data=json.dumps(body).encode(), method="POST", headers={
        "X-NCP-APIGW-API-KEY-ID": os.environ.get("NAVER_CLIENT_ID", ""),
        "X-NCP-APIGW-API-KEY": os.environ.get("NAVER_CLIENT_SECRET", ""),
        "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def _growth(ys):
    if len(ys) < 8:
        return None
    recent, before = sum(ys[-4:]) / 4, sum(ys[:-4]) / max(1, len(ys) - 4)
    return round(recent / before, 2) if before else None


def sourcing(prev):
    """쇼핑 인사이트(네이버 쇼핑 클릭 추이) + 검색어 트렌드로 요즘 뜨는 소싱 검색어를 고름. 판매가는 링크로 직접 확인."""
    if not (os.environ.get("NAVER_CLIENT_ID") and os.environ.get("NAVER_CLIENT_SECRET")):
        return prev.get("sourcing"), "네이버 API 키 없음"
    end = datetime.now(KST).date() - timedelta(days=1)
    start = end - timedelta(weeks=12)
    out = {ko: {"ko": ko, "zh": zh, "cat": cat,
                "s1688": "https://s.1688.com/selloffer/offer_search.htm?keywords=" + urllib.parse.quote(zh.encode("gbk")),
                "taobao": "https://s.taobao.com/search?q=" + urllib.parse.quote(zh)} for ko, zh, cat in SEEDS}
    groups: dict[str, list[str]] = {}
    for ko, _, cat in SEEDS:
        groups.setdefault(SEED_SHOP.get(ko, SHOP_CAT.get(cat, "50000008")), []).append(ko)
    for code, kws in groups.items():
        for i in range(0, len(kws), 5):
            grp = kws[i:i + 5]
            try:
                r = hub("/shopping/v1/category/keywords", {"startDate": start.isoformat(), "endDate": end.isoformat(), "timeUnit": "week",
                                                          "category": code, "keyword": [{"name": k, "param": [k]} for k in grp]})
                for res in r.get("results", []):
                    ys = [d["ratio"] for d in res.get("data", [])]
                    if res.get("title") in out:
                        out[res["title"]]["click"] = _growth(ys)
                time.sleep(0.2)
            except Exception as e:  # noqa: BLE001
                errors.append(f"쇼핑인사이트 {code}: {str(e)[:80]}")
    kws = list(out)
    for i in range(0, len(kws), 5):
        grp = kws[i:i + 5]
        try:
            r = hub("/search-trend/v1/search", {"startDate": start.isoformat(), "endDate": end.isoformat(), "timeUnit": "week",
                                                "keywordGroups": [{"groupName": k, "keywords": [k]} for k in grp]})
            for res in r.get("results", []):
                if res.get("title") in out:
                    out[res["title"]]["trend"] = _growth([d["ratio"] for d in res.get("data", [])])
            time.sleep(0.2)
        except Exception as e:  # noqa: BLE001
            errors.append(f"검색어트렌드: {str(e)[:80]}")
    items = [x for x in out.values() if x.get("click") is not None or x.get("trend") is not None]
    if not items:
        return prev.get("sourcing"), "네이버 API 호출 실패 (키·구독 확인)"
    for x in items:  # 쇼핑 클릭이 늘수록(=사려는 사람 증가) 높은 점수, 검색량 추세로 보정
        x["score"] = round((x.get("click") or 1) * 0.7 + (x.get("trend") or 1) * 0.3, 3)
    items.sort(key=lambda x: -x["score"])
    return {"updated": datetime.now(KST).isoformat(timespec="minutes"), "items": items}, None


def main():
    prev = {}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            prev = {}
    cny, usd = rates(prev)
    src, why = sourcing(prev)
    data = {"updated": datetime.now(KST).isoformat(timespec="minutes"), "cny": cny, "usd": usd,
            "news": news() or prev.get("news", []), "sourcing": src, "sourcingNote": why, "errors": errors[:20]}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"1위안={cny}원 1달러={usd}원, 뉴스 {len(data['news'])}건, 오류 {len(errors)}건")


if __name__ == "__main__":
    main()
