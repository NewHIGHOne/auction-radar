"""자동 권리판정 검증 — python scripts/test_court_rights.py

실제 사례 2025타경962(평택 고덕 디에트르리비에르 1501동 1002호)의 매각물건명세서·현황조사서
화면 내용을 법원 응답 형태로 옮겨, 사람이 한 분석(권리 깨끗함·임차인 0명·소유자만 전입·폐문)과
같은 결과가 나오는지 확인한다. 이름은 넣지 않는다.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from court_rights import judge, parse_detail, parse_survey, won_to_man  # noqa: E402

DETAIL_962 = {
    "dspslGdsDxdyInfo": {"ndstrcRghCtt": "해당사항없음", "tprtyRnkHypthcStngDts": "2023.12.27. 근저당",
                         "sprfcExstcDts": "해당사항없음", "gdsSpcfcRmk": "", "gdsSpcfcWrtYmd": "20261130"},
    "dstrtDemnInfo": [{"dstrtDemnLstprdYmd": "20260227"}],
}
SURVEY_962 = {
    "ipcheck": True,
    "dlt_ordTsLserLtn": [],
    "dlt_ordTsRlet": [{"gdsPossCtt": "", "lesCnt": 0}],
    "dma_curstExmnMngInf": {"exmnDtDts": "2025년12월16일16시45분",
                            "printRltnDts": "- 폐문으로 점유자를 만나지 못하여 점유관계를 알 수 없음.<br>- 전입세대확인서, 외국인체류확인서 등 열람결과 채무자(소유자) OOO외 등재인 없음."},
}
DETAIL_DANGER = {"dspslGdsDxdyInfo": {
    "ndstrcRghCtt": "매수인에게 대항할 수 있는 임차인 있음. 임차보증금 금80,000,000원을 매수인이 인수함",
    "tprtyRnkHypthcStngDts": "2020.05.10. 근저당", "sprfcExstcDts": "해당사항없음"}}
SURVEY_TENANT = {"ipcheck": True, "dlt_ordTsLserLtn": [
    {"mvinDtlCtt": "2019.03.02", "rgstryCrtcpCfmtnCtt": "2019.03.05", "lesDposDts": "금80,000,000원",
     "lesUsgDts": "주거", "lesPartCtt": "전부", "gdsPossCtt": "임차인 점유"}],
    "dlt_ordTsRlet": [{"gdsPossCtt": "임차인 점유", "lesCnt": 1}]}
SURVEY_LATE_TENANT = {"ipcheck": True, "dlt_ordTsLserLtn": [
    {"mvinDtlCtt": "2024.06.01", "lesDposDts": "금30,000,000원", "lesUsgDts": "주거"}],
    "dlt_ordTsRlet": [{"lesCnt": 1}]}


def check(name, cond):
    print(("통과 " if cond else "실패 ") + name)
    return cond


def main():
    ok = True
    d, s = parse_detail(DETAIL_962), parse_survey(SURVEY_962)
    r = judge(d, s)
    print(r)
    ok &= check("962 말소기준 2023.12.27 근저당", d["senior"] == {"date": "2023.12.27", "kind": "근저당"})
    ok &= check("962 권리 깨끗함", r["verdict"] == "clean")
    ok &= check("962 임차인 0명", "임차인 0명" in r["reasons"])
    ok &= check("962 소유자만 전입", any("소유자(채무자) 외 없음" in x for x in r["reasons"]))
    ok &= check("962 폐문", any("폐문" in x for x in r["reasons"]))
    ok &= check("962 명도 쉬움", r["evict"].startswith("쉬움"))
    ok &= check("962 배당요구종기", r["demandEnd"] == "2026.02.27")
    ok &= check("962 조사일", r["surveyDate"] == "2025.12.16")
    ok &= check("이름 저장 안 함", "OOO" not in str(r))

    r2 = judge(parse_detail(DETAIL_DANGER), parse_survey(SURVEY_TENANT))
    ok &= check("대항력 임차인 → 위험", r2["verdict"] == "danger")
    ok &= check("보증금 8000만", r2["tenants"][0]["deposit"] == 8000)

    r3 = judge(parse_detail(DETAIL_962), parse_survey(SURVEY_LATE_TENANT))
    ok &= check("늦은 임차인 → 깨끗(배당)", r3["verdict"] == "clean" and r3["evict"].startswith("보통"))

    r4 = judge(parse_detail(DETAIL_962), parse_survey({"ipcheck": False}))
    ok &= check("현황조사서 못 받으면 확인 필요", r4["verdict"] == "check")
    ok &= check("금액 변환", won_to_man("1억2천만원") == 12000 and won_to_man("5,000만원") == 5000 and won_to_man("금30,000,000원") == 3000)
    print("모두 통과" if ok else "실패 있음")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
