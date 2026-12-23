"""법원경매 매각물건명세서 요지 + 현황조사서 → 자동 권리판정.

입력은 법원경매정보 사이트 화면이 부르는 것과 같은 두 응답:
  - 물건상세  /pgj/pgj15B/selectAuctnCsSrchRslt.on  → data.dma_result
      dspslGdsDxdyInfo.ndstrcRghCtt          인수되는 권리 (매각물건명세서)
      dspslGdsDxdyInfo.tprtyRnkHypthcStngDts 최선순위 설정 = 말소기준권리
      dspslGdsDxdyInfo.sprfcExstcDts         매각으로 설정된 것으로 보는 지상권 등
      dstrtDemnInfo[0].dstrtDemnLstprdYmd    배당요구종기
  - 현황조사서 /pgj/pgj15B/selectCurstExmndc.on      → data
      dlt_ordTsLserLtn                       임차인(전입세대) 표
      dlt_ordTsRlet[0].gdsPossCtt / lesCnt   점유관계 / 임차인 수
      dma_curstExmnMngInf.printRltnDts       기타(폐문·전입세대 열람 결과)

저장소가 공개라서 사람 이름·주민번호·주소는 저장하지 않는다. 날짜·금액·판정 결과만 남긴다.
판정은 참고용이며, 애매하면 '확인 필요'쪽으로 보수적으로 둔다.
"""
from __future__ import annotations

import html
import re

_DATE = re.compile(r"(\d{4})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})")
_NONE = re.compile(r"^(해당\s*사항\s*)?없\s*음\.?$|^해당\s*없\s*음\.?$|^-$|^없음$")
SENIOR_KINDS = ["근저당", "담보가등기", "가등기", "가압류", "압류", "전세권", "경매개시결정", "저당"]
SPECIAL_WORDS = ["유치권", "법정지상권", "분묘기지권", "지상권", "임차권등기", "대항력", "선순위", "전세권", "가처분", "예고등기"]
OWNER_ONLY = re.compile(r"(?:채무자|소유자)[^가-힣]{0,3}(?:\(?\s*(?:소유자|채무자)\s*\)?)?[^가-힣]{0,3}외\s*(?:의\s*)?(?:등재인|전입세대|세대원?|전입자)\s*(?:이|은|는)?\s*없")


def clean(s) -> str:
    """제로폭 문자·태그·연속 공백 정리."""
    s = html.unescape(str(s or ""))
    s = re.sub(r"<br\s*/?>", " ", s)
    s = re.sub(r"<[^>]+>|[\u200b\u200c\u200d\ufeff\x07]", "", s)
    return re.sub(r"[\s\u3000]+", " ", s).strip()


def first_date(s) -> str:
    """'2023.12.27. 근저당' → '2023.12.27' (없으면 '')."""
    m = _DATE.search(str(s or ""))
    if not m:
        return ""
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1950 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31):
        return ""
    return f"{y:04d}.{mo:02d}.{d:02d}"


def is_substantive(s) -> bool:
    t = clean(s)
    return bool(t) and not _NONE.match(t.replace(" ", "")) and not _NONE.match(t)


def won_to_man(s) -> int:
    """'금50,000,000원' · '5,000만원' · '1억 2천만원' → 만원 단위 정수 (실패 0)."""
    t = re.sub(r"[금원\s,]", "", str(s or ""))
    if not t:
        return 0
    m = re.fullmatch(r"(?:(\d+)억)?(?:(\d+)천)?(?:(\d+)만)?", t.replace("천만", "천").replace("만", "만"))
    if m and any(m.groups()):
        eok, cheon, man = (int(x) if x else 0 for x in m.groups())
        return eok * 10000 + cheon * 1000 + man
    m = re.search(r"\d+", t)
    if not m:
        return 0
    v = int(m.group(0))
    return v // 10000 if v >= 100000 else v


def parse_senior(text) -> dict:
    t = clean(text)
    kind = next((k for k in SENIOR_KINDS if k in t), "")
    return {"date": first_date(t), "kind": kind}


def parse_detail(dma_result: dict) -> dict:
    """물건상세 dma_result → 명세서 요지 (이름 없는 값만)."""
    gds = dma_result.get("dspslGdsDxdyInfo") or {}
    if isinstance(gds, list):
        gds = gds[0] if gds else {}
    demn = dma_result.get("dstrtDemnInfo") or []
    if isinstance(demn, dict):
        demn = [demn]
    surv = clean(gds.get("ndstrcRghCtt"))
    lien = clean(gds.get("sprfcExstcDts"))
    remark = clean(" ".join(str(gds.get(k) or "") for k in ("gdsSpcfcRmk", "dspslGdsRmk")))
    return {
        "senior": parse_senior(gds.get("tprtyRnkHypthcStngDts")),
        "survivingRaw": surv, "lienRaw": lien, "remarkRaw": remark,
        "demandEnd": first_date((demn[0] or {}).get("dstrtDemnLstprdYmd") if demn else "")
                     or _ymd8((demn[0] or {}).get("dstrtDemnLstprdYmd") if demn else ""),
        "specDate": _ymd8(gds.get("gdsSpcfcWrtYmd")) or first_date(gds.get("gdsSpcfcWrtYmd")),
        "hasKeys": "ndstrcRghCtt" in gds or "tprtyRnkHypthcStngDts" in gds,
    }


def _ymd8(s) -> str:
    s = re.sub(r"\D", "", str(s or ""))
    return f"{s[:4]}.{s[4:6]}.{s[6:8]}" if len(s) == 8 else ""


def parse_survey(data: dict) -> dict:
    """현황조사서 응답 → 임차인·점유 요지 (이름·주소·주민번호는 읽지 않음)."""
    res = data.get("result") if isinstance(data.get("result"), dict) else data
    ok = bool(data.get("ipcheck") or (isinstance(res, dict) and res.get("ipcheck")))
    tenants = []
    for r in (res.get("dlt_ordTsLserLtn") or []) if isinstance(res, dict) else []:
        if not isinstance(r, dict):
            continue
        poss = clean(r.get("gdsPossCtt"))
        dep = won_to_man(r.get("lesDposDts"))
        conf = first_date(r.get("rgstryCrtcpCfmtnCtt"))
        usage, part = clean(r.get("lesUsgDts")), clean(r.get("lesPartCtt"))
        owner = bool(re.search(r"(소유자|채무자)[^가-힣]{0,4}(점유|거주|자가)", poss)) and "관계" not in poss
        kind = "소유자" if owner else "임차인" if (dep or conf or usage or part) else "관계미상"
        tenants.append({"movein": first_date(r.get("mvinDtlCtt")), "confirm": conf, "deposit": dep, "kind": kind})
    rlets = (res.get("dlt_ordTsRlet") or []) if isinstance(res, dict) else []
    r0 = rlets[0] if rlets and isinstance(rlets[0], dict) else {}
    mng = res.get("dma_curstExmnMngInf") if isinstance(res, dict) and isinstance(res.get("dma_curstExmnMngInf"), dict) else {}
    poss_text = clean(r0.get("gdsPossCtt"))
    etc = clean(mng.get("printRltnDts"))
    both = f"{poss_text} {etc}"
    if re.search(r"폐문", both):
        possession = "폐문 (조사 때 아무도 못 만남)"
    elif re.search(r"(소유자|채무자)[^가-힣]{0,4}(점유|거주)", both):
        possession = "소유자(채무자) 점유"
    elif re.search(r"임차인[^가-힣]{0,4}점유", both):
        possession = "임차인 점유"
    elif re.search(r"공실|비어\s*있|빈\s*집", both):
        possession = "빈집 추정"
    else:
        possession = "미상"
    les = r0.get("lesCnt")
    return {
        "ok": ok, "tenants": tenants, "possession": possession,
        "ownerOnly": bool(OWNER_ONLY.search(etc) or OWNER_ONLY.search(poss_text)),
        "tenantCount": les if isinstance(les, int) else (int(les) if str(les or "").isdigit() else None),
        "surveyDate": first_date(mng.get("exmnDtDts")),
    }


NOTE_WARN = [("대지권 미등기", r"대지권\s*미등기"), ("토지별도등기", r"토지\s*별도\s*등기")]


def recheck(rec: dict, note: str) -> dict:
    """저장된 '깨끗함' 판정을 물건 비고와 임차인 전입일로 다시 확인 → 놓친 것이 있으면 '확인 필요'로 내림."""
    if rec.get("verdict") != "clean":
        return rec
    warn = [f"비고에 '{n}'" for n, pat in NOTE_WARN if re.search(pat, note or "")]
    if any(t.get("kind") == "임차인" and not t.get("movein") for t in rec.get("tenants") or []):
        warn.append("임차인 전입일을 못 읽음 — 대항력 여부 확인")
        rec["reasons"] = [r for r in rec.get("reasons", []) if not r.startswith("임차인 전입 ?")]
    if warn:
        rec.update(verdict="check", label="⚠ 확인 필요", warn=(rec.get("warn") or []) + warn)
    return rec


def _special(text: str) -> list[str]:
    return [w for w in SPECIAL_WORDS if w in text]


def judge(detail: dict | None, survey: dict | None) -> dict:
    """두 문서 → {verdict: clean|check|danger, label, reasons, evict, ...}."""
    reasons, warn, bad = [], [], []
    d, s = detail or {}, survey or {}
    senior = (d.get("senior") or {}) if d else {}
    sdate = senior.get("date", "")
    if not d or not d.get("hasKeys"):
        warn.append("매각물건명세서 요지를 못 받음")
    else:
        reasons.append(f"말소기준권리 {sdate or '?'} {senior.get('kind') or ''}".strip())
        if not sdate:
            warn.append("말소기준권리 날짜를 못 읽음")
        if senior.get("kind") == "전세권":
            warn.append("최선순위가 전세권 — 전세권자 배당요구 여부 확인")
        surv, lien = d.get("survivingRaw", ""), d.get("lienRaw", "")
        if is_substantive(surv):
            if re.search(r"말소\s*동의|인수하지\s*(?:아니|않)|소멸", surv):
                warn.append("명세서 인수 권리란에 내용 있음 (소멸 예정 문구) — 원문 확인")
            else:
                bad.append("명세서에 '인수되는 권리' 있음" + (f" ({', '.join(_special(surv))})" if _special(surv) else ""))
        else:
            reasons.append("인수되는 권리 없음")
        if is_substantive(lien):
            bad.append("지상권·유치권 등 기재" + (f" ({', '.join(_special(lien))})" if _special(lien) else ""))
        rm = d.get("remarkRaw", "")
        for w in ("유치권", "법정지상권", "대항력", "인수", "지분", "재매각", "위반건축물", "임차권등기"):
            if w in rm and not re.search(w + r"[^.]{0,15}(없음|없다|아니)", rm):
                warn.append(f"명세서 비고에 '{w}'")
    if not s or not s.get("ok"):
        warn.append("현황조사서를 못 받음")
    else:
        ts = s.get("tenants") or []
        renters = [t for t in ts if t["kind"] == "임차인"]
        unknown = [t for t in ts if t["kind"] == "관계미상"]
        if s.get("tenantCount") == 0 and not renters:
            reasons.append("임차인 0명")
        for t in renters:
            if not t["movein"]:
                warn.append("임차인 전입일을 못 읽음 — 대항력 여부 확인")
            elif sdate and t["movein"] <= sdate:
                bad.append(f"대항력 임차인 (전입 {t['movein']} ≤ 말소기준) 보증금 {t['deposit'] or '?'}만 인수 가능")
            else:
                reasons.append(f"임차인 전입 {t['movein'] or '?'} — 말소기준보다 늦어 대항력 없음(배당으로 정리)")
        for t in unknown:
            if sdate and t["movein"] and t["movein"] <= sdate:
                warn.append(f"관계 미상 전입세대 {t['movein']} (말소기준보다 빠름) — 임차인인지 확인")
        if s.get("ownerOnly"):
            reasons.append("전입세대: 소유자(채무자) 외 없음")
        reasons.append(f"점유: {s.get('possession', '미상')}")
    if bad:
        verdict, label = "danger", "⛔ 위험 — 낙찰가 외에 떠안을 돈 있음"
    elif warn:
        verdict, label = "check", "⚠ 확인 필요"
    else:
        verdict, label = "clean", "✅ 권리 깨끗함 — 낙찰가 외 인수 없음"
    renters = [t for t in (s.get("tenants") or []) if t["kind"] == "임차인"]
    if verdict == "danger":
        evict = "어려움"
    elif renters:
        evict = "보통 (임차인 배당받고 나감)"
    elif s.get("ok"):
        evict = "쉬움 (소유자 상대 · 이사비 협상/인도명령)"
    else:
        evict = "미상"
    return {"verdict": verdict, "label": label, "bad": bad, "warn": warn, "reasons": reasons, "evict": evict,
            "demandEnd": d.get("demandEnd", ""), "specDate": d.get("specDate", ""),
            "surveyDate": s.get("surveyDate", ""), "tenants": s.get("tenants", [])}
