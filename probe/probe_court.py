"""법원경매 매각결과 조회 방식 확인용 1회성 점검 (요청 8회 이내, 천천히)."""
import json, sys, time, random, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import fetch_data as F

out = {}
s = F.CourtSession(); s.warm()

def post(path, body):
    time.sleep(random.uniform(4, 6))
    req = urllib.request.Request(F.COURT_BASE + path, data=json.dumps(body).encode(), headers={
        "User-Agent": F.BROWSER_UA, "Content-Type": "application/json;charset=UTF-8",
        "Accept": "application/json, text/plain, */*", "Referer": f"{F.COURT_BASE}/pgj/index.on",
        "Origin": F.COURT_BASE, "X-Requested-With": "XMLHttpRequest"})
    try:
        with s.opener.open(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return {"error": str(e)}

def trim(o, n=0):
    if isinstance(o, dict): return {k: trim(v, n+1) for k, v in list(o.items())[:80]}
    if isinstance(o, list): return [trim(v, n+1) for v in o[:3]] + ([f"...{len(o)}건"] if len(o) > 3 else [])
    return o

# 1) 진행 물건 검색 원본 한 줄 (법원코드·내부 사건번호 필드 확인)
r = s.search(1, "41", "220")
out["search_row"] = (r.get("dlt_srchResult") or [None])[0]
out["search_pageinfo"] = r.get("dma_pageInfo")
# 2) 법원 코드 목록
out["courts"] = trim(post("/pgj/pgjComm/selectCortOfcCdLst.on", {}))
# 3) 사건 상세 (진행 물건 하나로 형식 확인)
row = out["search_row"] or {}
cands = []
for k in ("csNo", "saNo", "userCsNo", "srnSaNo"):
    if row.get(k): cands.append(str(row[k]))
court = row.get("boCd") or row.get("cortOfcCd") or ""
out["case_try"] = {}
for cs in cands[:2]:
    out["case_try"][cs] = trim(post("/pgj/pgj15A/selectAuctnCsSrchRslt.on", {"dma_srchCsDtlInf": {"cortOfcCd": court, "csNo": cs}}))
# 4) 매각결과 검색 모드 후보 (지난 기간)
for code in ("0004602", "0004603"):
    cond = {k: "" for k in F.SEARCH_KEYS}
    cond.update({"cortAuctnSrchCondCd": code, "notifyLoc": "Y", "pgmId": "PGJ151M01", "rprsAdongSdCd": "41",
                 "rprsAdongSggCd": "220", "bidBgngYmd": "20261101", "bidEndYmd": "20261210"})
    body = {"dma_pageInfo": {"pageNo": "1", "pageSize": "40", "bfPageNo": "", "startRowNo": "", "totalCnt": "", "totalYn": "Y"},
            "dma_srchGdsDtlSrchInfo": cond}
    res = post("/pgj/pgjsearch/searchControllerMain.on", body)
    d = res.get("data") if isinstance(res, dict) else None
    out["mode_" + code] = {"pageInfo": (d or {}).get("dma_pageInfo"), "row": ((d or {}).get("dlt_srchResult") or [None])[0], "raw": trim(res) if not d else None}

Path("probe/result.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
print("done")
