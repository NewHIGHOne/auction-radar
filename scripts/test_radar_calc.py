"""레이더 계산 시험 (인터넷 없이): python scripts/test_radar_calc.py"""
import math
import os
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("DATA_GO_KR_KEY", "x")
import court_rights as cr  # noqa: E402
import fetch_cards as fc  # noqa: E402
import fetch_data as fd  # noqa: E402
import fetch_market as fm  # noqa: E402


def cx(apt, jibun):
    return {"type": "아파트", "region": "평택시", "dong": "용이동", "apt": apt, "jibun": jibun,
            "bands": [{"band": "국평(24~27평)", "count": 9, "median": 30000, "perPyeong": 1200, "area": 84.0}]}


def pick(building, addr, same):
    r = fd.pick_complex({"building": building, "address": addr}, same)
    return r and r["apt"]


# ── 경매: 같은 단지 고르기 (2026-12-23 실제로 잘못 붙었던 예)
S = [cx("평택용이2차푸르지오", "470-1"), cx("푸르지오1차", "471-1")]
assert pick("평택용이푸르지오", "경기도 평택시 용이동 471-1 101동", S) == "푸르지오1차"
S = [cx("힐스테이트평택3차(3-1블록)", "596"), cx("힐스테이트 평택2차", "597")]
assert pick("힐스테이트평택2차", "경기도 평택시 세교동 597 201동", S) == "힐스테이트 평택2차"
assert pick("힐스테이트평택2차", "경기도 평택시 어느길 1", S) == "힐스테이트 평택2차"   # 지번이 없어도 차수로 구분
assert pick("힐스테이트평택2차", "경기도 평택시 어느길 1", S[:1]) is None                  # 3차 시세를 2차에 붙이지 않음
S = [cx("부영2", "557"), cx("부영1", "555")]
assert pick("부영아파트", "경기도 평택시 세교동 555 101동", S) == "부영1"
S = [cx("제1동", "970-20")]
assert pick("제1동", "경기도 평택시 합정동 973-11 제1동 4층403호", S) is None              # 흔한 이름은 같은 건물로 보지 않음
S = [cx("고덕파라곤에듀포레", "2489-1"), cx("고덕파라곤", "1904-2")]
assert pick("고덕파라곤", "경기도 평택시 어느길 1", S) == "고덕파라곤"                       # 이름이 똑같은 단지 먼저

# ── 경매: 지분 매각에는 집 전체 시세·수익률을 붙이지 않음
RAW = {"srnSaNo": "2026타경1", "jiwonNm": "평택지원", "sclsUtilCd": "20104", "dspslUsgNm": "아파트", "hjguDong": "용이동",
       "buldNm": "가나", "printSt": "경기도 평택시 용이동 1 101동", "areaList": "84.0㎡", "gamevalAmt": 100000000,
       "minmaePrice": 70000000, "yuchalCnt": 1, "maeGiil": "20991231"}
mk = lambda note: fd.build_auction_item(dict(RAW, mulBigo=note), "평택시")
it = mk("지분매각, 공유자 우선매수신고는 1회에 한함"); fd.match_market(it, [cx("가나", "1")])
assert "지분 매각" in it["risks"] and it["market"] is None and "profit" not in it
it = mk(""); fd.match_market(it, [cx("가나", "1")])
assert it["market"] == 30000 and it["rate"] == 0.7
# 예상 수익 손계산: 최저가 7000만 → 비용 7000*(1+.011+.005)+800+4900*.045 = 8132.5, 순이익 30000*.995-8132.5
assert it["profit"] == round(30000 * .995 - 8132.5)

# ── 경매: 비고 위험 문구
assert "대지권 미등기·토지별도등기" in mk("대지권 미등기이나 대지권 유무는 알 수 없음")["risks"]
assert "지분 매각" in mk("목록2 지분매각(공유자우선매수권없음)")["risks"]
assert mk("인수되는 권리 없음, 유치권 신고 없음")["risks"] == []

# ── 경매: 권리판정
DET = {"hasKeys": True, "senior": {"date": "2017.09.08", "kind": "근저당"}, "survivingRaw": "", "lienRaw": "", "remarkRaw": ""}
ten = lambda mv: {"ok": True, "tenants": [{"movein": mv, "confirm": "", "deposit": 1000, "kind": "임차인"}], "possession": "미상"}
assert cr.judge(DET, ten(""))["verdict"] == "check"            # 전입일을 못 읽으면 깨끗함이라고 하지 않음
assert cr.judge(DET, ten("2016.01.01"))["verdict"] == "danger"
assert cr.judge(DET, ten("2020.01.01"))["verdict"] == "clean"
old = {"verdict": "clean", "label": "x", "warn": [], "reasons": [], "tenants": []}
assert cr.recheck(dict(old), "대지권 미등기이나 대지권 유무는 알 수 없음")["verdict"] == "check"
assert cr.recheck(dict(old), "일괄매각")["verdict"] == "clean"
twice = cr.recheck(cr.recheck(dict(old), "토지별도등기 있음"), "토지별도등기 있음")
assert twice["verdict"] == "check" and len(twice["warn"]) == 1

# ── 시장: 지표를 다른 방법으로 다시 계산해 비교
random.seed(7)
p, c = 100.0, []
for i in range(200):
    o = p; p *= math.exp(random.gauss(0, .03)); h, l = max(o, p) * (1 + random.random() * .01), min(o, p) * (1 - random.random() * .01)
    c.append({"t": i, "o": o, "h": h, "l": l, "c": p, "v": 100 + random.random() * 50})
a = fm.analyze(c)
cl = [x["c"] for x in c]
up = [max(y - x, 0) for x, y in zip(cl, cl[1:])]; dn = [max(x - y, 0) for x, y in zip(cl, cl[1:])]
w = [(13 / 14) ** (len(up) - 1 - i) / 14 for i in range(14, len(up))]
seed = (13 / 14) ** (len(up) - 14)
G = seed * sum(up[:14]) / 14 + sum(x * y for x, y in zip(w, up[14:])); L = seed * sum(dn[:14]) / 14 + sum(x * y for x, y in zip(w, dn[14:]))
assert abs(a["rsi"] - 100 * G / (G + L)) < 1e-9
tr = [max(c[i]["h"], c[i - 1]["c"]) - min(c[i]["l"], c[i - 1]["c"]) for i in range(186, 200)]
assert abs(a["atr"] - sum(tr) / 14) < 1e-9
assert abs(a["ma200"] - sum(cl) / 200) < 1e-9
hi, lo = max(x["h"] for x in c[-90:]), min(x["l"] for x in c[-90:])
assert a["fib"]["hi"] == hi and a["fib"]["lo"] == lo
res = [c[i]["h"] for i in range(2, 198) if c[i]["h"] > max(c[i - 1]["h"], c[i - 2]["h"]) and c[i]["h"] >= max(c[i + 1]["h"], c[i + 2]["h"])][-1]
sup = [c[i]["l"] for i in range(2, 198) if c[i]["l"] < min(c[i - 1]["l"], c[i - 2]["l"]) and c[i]["l"] <= min(c[i + 1]["l"], c[i + 2]["l"])][-1]
assert (a["frac"]["res"], a["frac"]["sup"]) == (res, sup)

# ── 시장: 목록에서 빠진 코인도 7일 성적에 들어감
now = datetime.now(fm.KST)
row = lambda sym, d: {"at": (now - timedelta(days=d)).isoformat(timespec="minutes"), "kind": "coins", "sym": sym, "name": sym, "tf": "1d", "sig": "골든존", "p0": 100}
asked = []
fm.last_price = lambda s: asked.append(s) or 50
D = {"coins": {"items": [{"sym": "UP", "tf": {"1d": {"price": 110}}}]}, "stocks": {"items": []}}
fm.update_track(D, {"alertTrack": [row("UP", 8), row("GONE", 8), row("NEW", 1)]}, [], now)
assert asked == ["GONE"] and D["trackStats"]["골든존"] == {"n": 2, "win": 50, "med": -20.0}
assert [x.get("r7") for x in D["alertTrack"]] == [10.0, -50.0, None]

# ── 시장: 골든존·전략 조합은 표시만 하고 점수·알림에는 쓰지 않음 (2026-12-23 검증 결과)
gz = [{"t": i, "o": 100 + i, "h": 101.5 + i, "l": 99.5 + i, "c": 101 + i, "v": 100} for i in range(60)]
lo0, hi0 = 99.5, 160.5
for k in range(6):
    q = hi0 - (hi0 - lo0) * .55 * (k + 1) / 6
    gz.append({"t": 60 + k, "o": q + 5, "h": q + 5.5, "l": q - .5, "c": q, "v": 100})
g = fm.analyze(gz)
other = {"프랙탈 돌파": 2, "저항 위": 1, "지지 이탈": -2, "과매도": 1, "강세 지속": 1, "매집 의심": 1}
assert "골든존" in g["signals"] and g["score"] == sum(other.get(x, 0) for x in g["signals"]) + (g["trend"] == "상승")
assert fm.ALERT_SIGS == ["과매도"]

# ── 카드: 일본 원가·7일 전 값 (한국 날짜 기준)
fees = {"jpShipKrw": 15000, "dutyPct": 8, "vatPct": 10}
assert fc.landed_jp(6000, 8.2809, fees) == round((6000 * 8.2809 + 15000) * 1.08 * 1.1)
day = lambda n: (datetime.now(fc.KST).date() - timedelta(days=n)).isoformat()
assert fc.back([[day(8), 1], [day(7), 2], [day(6), 3]], 7) == 2
print("레이더 계산 시험 모두 통과")
