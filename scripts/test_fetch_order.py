"""수집 순서·중단 대비 시험 (인터넷 없이): python scripts/test_fetch_order.py"""
import json, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("DATA_GO_KR_KEY", "x")
import fetch_data as f

ITEM = {"court": "평택지원", "case": "2025타경1", "itemNo": "1", "boCd": "B", "type": "아파트", "usage": "아파트", "region": "평택시",
        "dong": "고덕동", "building": "가나", "address": "", "area": 84.0, "appraisal": 100, "minPrice": 70, "fails": 1,
        "saleDate": "20991231", "coord": [37, 127]}


def setup():
    f.DATA_DIR = Path(tempfile.mkdtemp())
    f.save_json("auction.json", {"updated": "2000-01-01", "items": [dict(ITEM, case="2024타경9", saleDate="20000101")], "ended": []})
    f.save_json("trades.json", {"complexes": []})
    f.save_json("sold.json", {"items": [], "pending": [], "checked": []})
    f.fetch_onbid = lambda *a: []
    f.fetch_rent = lambda *a: []
    f.geocode = lambda q: None
    f.collect_sold = lambda *a: None
    for k in ("COURT_ONLY", "ONLY_IF_STALE"):
        os.environ.pop(k, None)


def data(n="auction.json"):
    return json.loads((f.DATA_DIR / n).read_text(encoding="utf-8"))


# 1) 시세 수집 도중 끊겨도 경매 목록은 이미 저장돼 있음
setup()
f.fetch_court = lambda c, g: [dict(ITEM)]
def boom(*a): raise KeyboardInterrupt
f.fetch_rtms = boom
try:
    f.main()
except KeyboardInterrupt:
    pass
assert data()["updated"] == f.today().isoformat() and data()["items"][0]["case"] == "2025타경1"

# 2) 정상 실행: 권리분석이 맨 마지막, ended 유지
setup(); order = []
f.fetch_rtms = lambda *a: order.append("rtms") or []
f.collect_rights = lambda items: order.append("rights")
assert f.main() == 0 and order[-1] == "rights" and order.count("rights") == 1 and "ended" in data()

# 3) 법원 사이트를 못 열면 이전 목록·날짜 유지
setup(); f.fetch_court = lambda c, g: None
assert f.main() == 0 and data()["updated"] == "2000-01-01" and data()["items"][0]["case"] == "2024타경9"

# 4) 저녁 재시도는 오늘 이미 받았으면 법원에 접속하지 않음
setup(); d = data(); d["updated"] = f.today().isoformat(); f.save_json("auction.json", d)
os.environ.update(COURT_ONLY="true", ONLY_IF_STALE="true")
def never(*a): raise AssertionError("접속하면 안 됨")
f.fetch_court = never
assert f.main() == 0

# 5) 시간 한도가 지나면 권리분석이 법원에 접속하지 않음
setup()
import importlib; g = importlib.reload(f); g.DATA_DIR = Path(tempfile.mkdtemp())
g.RUN_START -= 99 * 60; g.CourtSession.warm = lambda self: None; g._court_post = never
g.collect_rights([dict(ITEM)])
assert (g.DATA_DIR / "rights.json").exists()
print("수집 순서 시험 5개 통과")
