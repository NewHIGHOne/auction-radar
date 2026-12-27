"""구매대행 레이더 데이터.

환율: frankfurter.app(유럽중앙은행) → 막히면 open.er-api.com (1위안·1달러가 몇 원인지)
뉴스: 구글 뉴스 RSS — 구매대행·플랫폼 정책 변경 소식
소싱 후보: 네이버 API HUB 쇼핑 인사이트(쇼핑 클릭 추이) + 검색어 트렌드 — 최근 4주 ÷ 이전 8주, 작년 같은 때와도 비교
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


# (한국어 검색어, 중국어 검색어, 판매 카테고리 번호 — 화면의 CATS 순서, 네이버 쇼핑 대분류 끝 두 자리)
# 전기·어린이·식기·식품·화장품처럼 KC·식약처 대상이 많은 품목은 뺐습니다
SEEDS = [
    ("접이식 수납박스", "折叠收纳箱", 0, "04"), ("옷장 정리함", "衣柜收纳盒", 0, "08"), ("이불 압축팩", "被子真空压缩袋", 0, "08"),
    ("리빙박스", "整理箱", 0, "08"), ("틈새수납장", "夹缝收纳柜", 0, "04"), ("냉장고 정리용기", "冰箱收纳盒", 0, "08"),
    ("싱크대 하부 선반", "水槽下置物架", 0, "08"), ("무타공 욕실선반", "免打孔浴室置物架", 0, "08"), ("규조토 발매트", "硅藻泥地垫", 0, "08"),
    ("돌돌이", "粘毛器", 0, "08"), ("유리창 청소도구", "擦窗神器", 0, "08"), ("빨래바구니", "脏衣篮", 0, "08"),
    ("신발정리대", "鞋架", 0, "08"), ("멀티탭 정리함", "电线收纳盒", 0, "08"), ("서랍 칸막이", "抽屉分隔板", 0, "08"),
    ("문걸이 후크", "门后挂钩", 0, "08"), ("빨래건조대", "晾衣架", 0, "08"), ("논슬립 옷걸이", "防滑衣架", 0, "08"),
    ("바지걸이", "裤架", 0, "08"), ("세탁망", "洗衣袋", 0, "08"), ("압축봉", "伸缩杆", 0, "08"),
    ("샤워커튼", "浴帘", 0, "08"), ("욕실 슬리퍼", "浴室拖鞋", 0, "08"), ("변기솔", "马桶刷", 0, "08"),
    ("배수구 거름망", "地漏过滤网", 0, "08"), ("욕실 청소솔", "浴室清洁刷", 0, "08"), ("스퀴지", "玻璃刮水器", 0, "08"),
    ("극세사 행주", "超细纤维抹布", 0, "08"), ("밀대걸레", "平板拖把", 0, "08"), ("빗자루 세트", "扫把套装", 0, "08"),
    ("휴지통", "垃圾桶", 0, "08"), ("분리수거함", "分类垃圾桶", 0, "08"), ("비닐봉투 정리함", "塑料袋收纳盒", 0, "08"),
    ("양념통 정리대", "调料置物架", 0, "08"), ("칫솔걸이", "牙刷架", 0, "08"), ("수건걸이", "毛巾架", 0, "08"),
    ("휴지걸이", "纸巾架", 0, "08"), ("키친타올 걸이", "厨房纸巾架", 0, "08"), ("화장품 정리함", "化妆品收纳盒", 0, "08"),
    ("약통", "药盒", 0, "08"), ("문풍지", "门窗密封条", 0, "08"), ("단열 에어캡", "保温气泡膜", 0, "08"),
    ("방풍비닐", "挡风塑料膜", 0, "08"), ("문틈막이", "门底密封条", 0, "08"), ("창문 가림막", "窗户贴膜", 2, "04"),
    ("방충망 보수테이프", "纱窗修补贴", 0, "08"), ("곰팡이 방지 테이프", "防霉胶带", 0, "08"), ("양면테이프", "双面胶", 0, "08"),
    ("가구 발커버", "家具脚垫", 0, "08"), ("소음방지패드", "防噪音脚垫", 0, "08"), ("화분 받침대", "花盆架", 2, "08"),
    ("원예 화분", "花盆", 2, "08"), ("물뿌리개", "浇水壶", 0, "08"), ("원예가위", "园艺剪刀", 0, "08"),
    ("공구함", "工具箱", 0, "08"), ("작업장갑", "劳保手套", 0, "08"), ("줄자", "卷尺", 0, "08"),
    ("드라이버 세트", "螺丝刀套装", 0, "08"), ("접이식 카트", "折叠手推车", 0, "08"), ("장바구니 카트", "购物车", 0, "08"),
    ("독서대", "阅读架", 0, "08"), ("모니터 받침대", "显示器增高架", 0, "03"), ("노트북 거치대", "笔记本支架", 0, "03"),
    ("휴대폰 거치대", "手机支架", 0, "03"), ("태블릿 거치대", "平板支架", 0, "03"), ("마우스패드", "鼠标垫", 0, "03"),
    ("손목 보호대", "护腕", 0, "07"), ("책상 정리함", "桌面收纳盒", 0, "08"), ("데스크매트", "桌垫", 0, "08"),
    ("북엔드", "书立", 0, "08"), ("바인더", "文件夹", 0, "08"), ("다이어리", "手账本", 0, "08"),
    ("마스킹테이프", "和纸胶带", 0, "08"), ("스티커 보관북", "贴纸收纳册", 0, "08"), ("카드 바인더", "卡册", 0, "08"),
    ("만년 달력", "万年历", 2, "04"), ("탁상시계", "台钟", 2, "04"), ("벽시계", "挂钟", 2, "04"),
    ("포장 상자", "包装盒", 0, "08"), ("선물 포장지", "礼品包装纸", 0, "08"), ("캠핑의자", "露营椅", 0, "07"),
    ("캠핑테이블", "露营桌", 0, "07"), ("타프", "天幕", 0, "07"), ("캠핑 수납박스", "露营收纳箱", 0, "07"),
    ("캠핑 매트", "露营垫", 0, "07"), ("돗자리", "野餐垫", 0, "07"), ("침낭", "睡袋", 0, "07"),
    ("해먹", "吊床", 0, "07"), ("등산스틱", "登山杖", 0, "07"), ("등산 스패츠", "登山雪套", 0, "07"),
    ("아이젠", "冰爪", 0, "07"), ("등산가방", "登山包", 1, "07"), ("요가매트", "瑜伽垫", 0, "07"),
    ("폼롤러", "泡沫轴", 0, "07"), ("운동 밴드", "弹力带", 0, "07"), ("푸쉬업바", "俯卧撑架", 0, "07"),
    ("스트레칭보드", "拉筋板", 0, "07"), ("짐볼", "瑜伽球", 0, "07"), ("줄넘기", "跳绳", 0, "07"),
    ("악력기", "握力器", 0, "07"), ("무릎보호대", "护膝", 0, "07"), ("골프 양말", "高尔夫袜子", 1, "07"),
    ("골프장갑", "高尔夫手套", 1, "07"), ("골프공 주머니", "高尔夫球袋", 0, "07"), ("수영가방", "游泳包", 1, "07"),
    ("수모", "泳帽", 1, "07"), ("낚시 의자", "钓鱼椅", 0, "07"), ("낚시 태클박스", "钓鱼工具箱", 0, "07"),
    ("배드민턴 가방", "羽毛球包", 1, "07"), ("볼링 아대", "保龄球护腕", 0, "07"), ("자전거 거치대", "自行车支架", 3, "07"),
    ("자전거 가방", "自行车包", 3, "07"), ("자전거 장갑", "骑行手套", 3, "07"), ("스키 장갑", "滑雪手套", 1, "07"),
    ("바라클라바", "滑雪头套", 1, "01"), ("넥워머", "围脖", 1, "01"), ("방한장갑", "保暖手套", 1, "01"),
    ("터치장갑", "触屏手套", 1, "01"), ("털모자", "毛线帽", 1, "01"), ("비니", "冷帽", 1, "01"),
    ("귀마개", "耳罩", 1, "01"), ("머플러", "围巾", 1, "01"), ("숄", "披肩", 1, "01"),
    ("수면양말", "睡眠袜", 1, "01"), ("수면잠옷", "睡衣", 1, "00"), ("기모레깅스", "加绒打底裤", 1, "00"),
    ("레깅스", "瑜伽裤", 1, "00"), ("발열내의", "发热内衣", 1, "00"), ("플리스 자켓", "抓绒外套", 1, "00"),
    ("경량패딩", "轻薄羽绒服", 1, "00"), ("털실내화", "毛绒拖鞋", 1, "01"), ("거실화", "室内拖鞋", 1, "01"),
    ("방한부츠", "雪地靴", 1, "01"), ("키높이 깔창", "增高鞋垫", 1, "01"), ("신발 건조제", "鞋子除湿", 0, "01"),
    ("여성 크로스백", "斜挎包女", 1, "01"), ("에코백", "帆布包", 1, "01"), ("보스턴백", "波士顿包", 1, "01"),
    ("백팩", "双肩包", 1, "01"), ("힙색", "腰包", 1, "01"), ("카드지갑", "卡包", 1, "01"),
    ("장지갑", "长款钱包", 1, "01"), ("벨트", "腰带", 1, "01"), ("선글라스 케이스", "太阳镜盒", 1, "01"),
    ("버킷햇", "渔夫帽", 1, "01"), ("볼캡", "棒球帽", 1, "01"), ("헤어클립", "发夹", 1, "01"),
    ("머리끈", "发圈", 1, "01"), ("헤어밴드", "发带", 1, "01"), ("양말 세트", "袜子套装", 1, "01"),
    ("여행 파우치", "旅行收纳包", 1, "01"), ("여권케이스", "护照夹", 1, "01"), ("캐리어 커버", "行李箱保护套", 1, "01"),
    ("목베개", "U型枕", 0, "08"), ("보조가방", "手提袋", 1, "01"), ("방수가방", "防水包", 1, "07"),
    ("장우산", "长柄雨伞", 1, "01"), ("3단우산", "三折伞", 1, "01"), ("우비", "雨衣", 1, "01"),
    ("장화", "雨靴", 1, "01"), ("러그", "地毯", 2, "04"), ("발매트", "地垫", 2, "04"),
    ("암막커튼", "遮光窗帘", 2, "04"), ("방한커튼", "保暖门帘", 2, "04"), ("쉬폰커튼", "雪纺窗帘", 2, "04"),
    ("식탁보", "桌布", 2, "04"), ("쿠션커버", "抱枕套", 2, "04"), ("방석", "坐垫", 2, "04"),
    ("소파커버", "沙发套", 2, "04"), ("무릎담요", "膝盖毯", 2, "04"), ("극세사 이불", "超细纤维被子", 2, "04"),
    ("침대패드", "床垫罩", 2, "04"), ("베개커버", "枕套", 2, "04"), ("경추베개", "颈椎枕", 2, "04"),
    ("벽선반", "墙上置物架", 2, "04"), ("행거", "落地衣架", 2, "04"), ("조화", "仿真花", 2, "04"),
    ("액자", "装饰画", 2, "04"), ("포스터", "海报", 2, "04"), ("패브릭 포스터", "挂布", 2, "04"),
    ("벽지 스티커", "墙贴", 2, "04"), ("단열벽지", "保温墙纸", 2, "04"), ("전신거울", "全身镜", 2, "04"),
    ("탁상거울", "台式镜子", 2, "04"), ("인테리어 소품", "家居摆件", 2, "04"), ("디퓨저 스틱", "香薰藤条", 2, "04"),
    ("파티션", "屏风", 2, "04"), ("좌식테이블", "矮桌", 2, "04"), ("접이식 테이블", "折叠桌", 2, "04"),
    ("크리스마스 리스", "圣诞花环", 2, "04"), ("트렁크 정리함", "后备箱收纳箱", 3, "08"), ("차량용 햇빛가리개", "汽车遮阳挡", 3, "08"),
    ("차량용 시트커버", "汽车座套", 3, "08"), ("핸들커버", "方向盘套", 3, "08"), ("차량용 방석", "汽车坐垫", 3, "08"),
    ("차량용 쓰레기통", "车载垃圾桶", 3, "08"), ("차량용 컵홀더", "车载杯架", 3, "08"), ("차량용 목쿠션", "汽车头枕", 3, "08"),
    ("성에제거기", "除霜铲", 3, "08"), ("앞유리 커버", "前挡风玻璃罩", 3, "08"), ("세차타올", "洗车毛巾", 3, "08"),
    ("세차솔", "洗车刷", 3, "08"), ("스노우체인", "防滑链", 3, "08"), ("차량용 틈새쿠션", "座椅缝隙塞", 3, "08"),
    ("주차번호판", "停车号码牌", 3, "08"), ("강아지 하네스", "狗胸背带", 4, "08"), ("강아지 리드줄", "狗牵引绳", 4, "08"),
    ("강아지 방석", "狗垫子", 4, "08"), ("강아지 옷", "狗衣服", 4, "08"), ("강아지 패딩", "狗羽绒服", 4, "08"),
    ("강아지 계단", "狗楼梯", 4, "08"), ("강아지 이동가방", "宠物外出包", 4, "08"), ("노즈워크", "嗅闻垫", 4, "08"),
    ("강아지 장난감", "狗玩具", 4, "08"), ("배변판", "狗厕所", 4, "08"), ("고양이 스크래쳐", "猫抓板", 4, "08"),
    ("고양이 숨숨집", "猫窝", 4, "08"), ("캣타워", "猫爬架", 4, "08"), ("고양이 장난감", "猫玩具", 4, "08"),
    ("고양이 화장실", "猫砂盆", 4, "08"), ("애견 빗", "宠物梳子", 4, "08"), ("고양이 해먹", "猫吊床", 4, "08"),
    ("강아지 넥카라", "宠物伊丽莎白圈", 4, "08"), ("펫 유모차", "宠物推车", 4, "08"), ("고양이 이동장", "猫咪航空箱", 4, "08"),
]


# 네이버 API HUB (2026.7.31부터 개발자센터 신규 발급 중단·쇼핑 검색 API 종료 → API HUB 의 쇼핑 인사이트로 대체)
HUB = "https://naverapihub.apigw.ntruss.com"
SHOP = "500000"


def hub(path, body):
    req = urllib.request.Request(HUB + path, data=json.dumps(body).encode(), method="POST", headers={
        "X-NCP-APIGW-API-KEY-ID": os.environ.get("NAVER_CLIENT_ID", ""),
        "X-NCP-APIGW-API-KEY": os.environ.get("NAVER_CLIENT_SECRET", ""),
        "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def _series(data, last):
    """빠진 주는 0으로 채운 56주 목록 (last = 마지막 완전한 주의 월요일)."""
    m = {d["period"][:10]: d["ratio"] for d in data}
    return [m.get((last - timedelta(weeks=55 - i)).isoformat(), 0) for i in range(56)]


def _growth(ys):
    """(최근 4주 ÷ 이전 8주, 최근 4주 ÷ 작년 같은 4주). 자료가 적으면 None."""
    if sum(1 for y in ys[-12:] if y > 0) < 10:
        return None, None
    recent, before, year = sum(ys[-4:]) / 4, sum(ys[-12:-4]) / 8, ys[:4]
    return round(recent / before, 2), round(recent / (sum(year) / 4), 2) if all(year) else None


def _batches(xs):
    return [xs[i:i + 5] for i in range(0, len(xs), 5)]


def sourcing(prev):
    """쇼핑 인사이트(네이버 쇼핑 클릭 추이) + 검색어 트렌드로 요즘 뜨는 소싱 검색어를 고름. 판매가는 링크로 직접 확인."""
    if not (os.environ.get("NAVER_CLIENT_ID") and os.environ.get("NAVER_CLIENT_SECRET")):
        return prev.get("sourcing"), "네이버 API 키 없음"
    today = datetime.now(KST).date()
    end = today - timedelta(days=today.weekday() + 1)      # 지난 일요일 — 덜 끝난 이번 주를 넣으면 전부 줄어든 것처럼 보임
    last = end - timedelta(days=6)
    span = {"startDate": (last - timedelta(weeks=55)).isoformat(), "endDate": end.isoformat(), "timeUnit": "week"}
    out = {ko: {"ko": ko, "zh": zh, "cat": cat,
                "s1688": "https://s.1688.com/selloffer/offer_search.htm?keywords=" + urllib.parse.quote(zh.encode("gbk")),
                "taobao": "https://s.taobao.com/search?q=" + urllib.parse.quote(zh)} for ko, zh, cat, _ in SEEDS}

    def clicks(code, kws):
        for grp in _batches(kws):
            try:
                r = hub("/shopping/v1/category/keywords", {**span, "category": SHOP + code, "keyword": [{"name": k, "param": [k]} for k in grp]})
                for res in r.get("results", []):
                    g, y = _growth(_series(res.get("data", []), last))
                    if res.get("title") in out and g is not None:
                        out[res["title"]].update(click=g, yoy=y)
            except Exception as e:  # noqa: BLE001
                errors.append(f"쇼핑인사이트 {code}: {str(e)[:80]}")
            time.sleep(0.15)

    first = {ko: code for ko, _, _, code in SEEDS}
    for code in sorted(set(first.values())):
        clicks(code, [k for k in first if first[k] == code])
    for code in ("08", "04"):                               # 분류가 달라 자료가 없던 검색어는 다른 대분류에서 한 번 더
        clicks(code, [k for k in first if first[k] != code and out[k].get("click") is None])
    for grp in _batches(list(out)):
        try:
            r = hub("/search-trend/v1/search", {**span, "keywordGroups": [{"groupName": k, "keywords": [k]} for k in grp]})
            for res in r.get("results", []):
                if res.get("title") in out:
                    out[res["title"]]["trend"] = _growth(_series(res.get("data", []), last))[0]
        except Exception as e:  # noqa: BLE001
            errors.append(f"검색어트렌드: {str(e)[:80]}")
        time.sleep(0.15)
    items = [x for x in out.values() if x.get("click") is not None or x.get("trend") is not None]
    if not items:
        return prev.get("sourcing"), "네이버 API 호출 실패 (키·구독 확인)"
    for x in items:  # 쇼핑 클릭이 늘수록 높은 점수, 검색량으로 보정. 한쪽 자료가 없으면 튀지 않게 1.2까지만 인정
        c, t = x.get("click"), x.get("trend")
        x["thin"] = c is None or t is None
        x["score"] = round(c * 0.7 + t * 0.3, 3) if not x["thin"] else round(min(c or t, 1.2), 3)
    items.sort(key=lambda x: -x["score"])
    return {"updated": datetime.now(KST).isoformat(timespec="minutes"), "until": end.isoformat(), "seeds": len(SEEDS), "items": items}, None


# ---------- 중국 구매대행 자동 거르기 ----------
# 무게는 상품 종류로 어림한 값(가정). 요금은 배대지 비교표(2026-07-02, 짐스캐너)의 중간값 근처. 부피무게가 크면 더 나옵니다
SHIP = {0.5: 6300, 1: 6900, 2: 8900, 3: 10900, 5: 14900}
AGENT = 1500
BIG = {"리빙박스", "틈새수납장", "빨래건조대", "휴지통", "분리수거함", "방풍비닐", "접이식 카트", "장바구니 카트", "캠핑의자", "캠핑테이블", "캠핑 매트", "해먹",
       "러그", "소파커버", "극세사 이불", "침대패드", "행거", "전신거울", "파티션", "좌식테이블", "접이식 테이블", "차량용 시트커버", "강아지 계단", "캣타워", "고양이 화장실",
       "펫 유모차", "고양이 이동장", "자전거 거치대", "신발정리대", "벽선반", "고양이 숨숨집", "빨래바구니", "단열벽지", "낚시 의자", "싱크대 하부 선반", "단열 에어캡"}
HEAVY = {"스노우체인": 5, "스트레칭보드": 3, "폼롤러": 2, "모니터 받침대": 3, "요가매트": 2, "타프": 3, "침낭": 2, "공구함": 3, "밀대걸레": 2, "빗자루 세트": 2, "캠핑 수납박스": 3,
         "트렁크 정리함": 2, "암막커튼": 2, "방한커튼": 2, "쉬폰커튼": 1, "규조토 발매트": 2, "접이식 수납박스": 2, "방한부츠": 2, "푸쉬업바": 2, "낚시 태클박스": 2, "고양이 스크래쳐": 2,
         "경추베개": 2, "화분 받침대": 2, "원예 화분": 3, "포장 상자": 2, "배변판": 2, "차량용 방석": 2, "강아지 방석": 2}
LIGHT = {"바라클라바", "등산 스패츠", "스키 장갑", "세탁망", "귀마개", "터치장갑", "비니", "넥워머", "털모자", "고양이 장난감", "머리끈", "머플러", "약통", "카드 바인더", "양말 세트", "방한장갑",
         "강아지 패딩", "강아지 옷", "장지갑", "카드지갑", "수모", "골프장갑", "골프 양말", "볼캡", "버킷햇", "헤어클립", "헤어밴드", "벨트", "선글라스 케이스", "여권케이스", "강아지 하네스",
         "강아지 리드줄", "강아지 넥카라", "애견 빗", "에코백", "여행 파우치", "쿠션커버", "베개커버", "마스킹테이프", "손목 보호대", "무릎보호대", "볼링 아대", "작업장갑", "자전거 장갑", "수면양말", "숄"}
SIZED = {"수면잠옷", "기모레깅스", "레깅스", "발열내의", "플리스 자켓", "경량패딩", "방한부츠", "털실내화", "거실화", "장화"}
WINTER = {"바라클라바", "스노우체인", "등산 스패츠", "아이젠", "스키 장갑", "귀마개", "터치장갑", "비니", "넥워머", "털모자", "머플러", "숄", "방한장갑", "방한부츠", "발열내의", "기모레깅스",
          "플리스 자켓", "경량패딩", "강아지 패딩", "털실내화", "수면양말", "수면잠옷", "극세사 이불", "방한커튼", "문풍지", "단열 에어캡", "방풍비닐", "단열벽지", "성에제거기", "앞유리 커버", "무릎담요"}
YEAREND = {"크리스마스 리스", "선물 포장지", "다이어리", "만년 달력"}
DUTY = {"약통": "입에 닿는 약을 담아 식약처·의료용품 확인이 필요", "스노우체인": "차량 안전 부품이라 사고 책임이 큼", "카드 바인더": "캐릭터 그림이 있으면 상표권·저작권 문제"}


def screen(items, cny, today):
    """해외 구매대행으로 볼 만한지 자동 판정. ok=가격만 확인하면 됨, no=이유가 있어 제외. 판매가·매입가는 직접 확인해야 하므로 여기서 통과를 확정하지 않습니다."""
    for x in items:
        k, why = x["ko"], []
        c, t, y = x.get("click"), x.get("trend"), x.get("yoy")
        kg = 5 if k in BIG else HEAVY.get(k, 0.5 if k in LIGHT else 1)
        if x.get("thin") or (c or 0) < 1.15 or (t or 0) < 1:
            why.append("관심이 뚜렷하게 늘지 않음")
        if k in BIG:
            why.append("부피가 커서 국제배송비가 많이 듦")
        if k in SIZED:
            why.append("사이즈 반품이 잦음")
        if k in YEAREND and today.month in (12, 1):
            why.append("배송 2주면 시즌이 끝남")
        if k in WINTER and today.month in (2, 3, 4, 5, 6, 7, 8):
            why.append("겨울 상품이라 시즌이 지남")
        if y is not None and y < 0.7:
            why.append("작년 같은 때보다 크게 줄어듦")
        if k in DUTY:
            why.append(DUTY[k])
        fix = SHIP[kg] + AGENT
        x["scr"] = {"ok": not why, "why": why, "kg": kg, "ship": SHIP[kg]}
        # 상품값(위안)별 최저 판매가: 쿠팡 10.8%+부가세, 간이 부가세 1.5%, 건당 3,000원과 15% 중 큰 쪽
        x["scr"]["floor"] = {str(yu): floor_price(yu * cny * 1.03 + fix) for yu in (20, 40, 80)}
    return items


def floor_price(cost, plat=0.108 * 1.1, vat=0.015):
    """순이익이 3,000원 이상이고 판매가의 15% 이상이 되는 가장 낮은 판매가 (100원 단위 올림)."""
    base = cost * (1 - vat)
    p = max((base + 3000) / (1 - plat - vat), base / (1 - plat - vat - 0.15))
    return int(-(-p // 100) * 100)


def main():
    prev = {}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            prev = {}
    cny, usd = rates(prev)
    src, why = sourcing(prev)
    if src and src.get("items"):
        screen(src["items"], cny, datetime.now(KST).date())
    data = {"updated": datetime.now(KST).isoformat(timespec="minutes"), "cny": cny, "usd": usd,
            "news": news() or prev.get("news", []), "sourcing": src, "sourcingNote": why, "errors": errors[:20]}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"1위안={cny}원 1달러={usd}원, 뉴스 {len(data['news'])}건, 오류 {len(errors)}건")


if __name__ == "__main__":
    main()
