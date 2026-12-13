"""법원경매 매각결과 검색(0004602) 응답 분포 확인 (요청 3회)."""
import json, sys, time, random, urllib.request, collections
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import fetch_data as F

s = F.CourtSession(); s.warm()
def post(body):
    time.sleep(random.uniform(4, 6))
    req = urllib.request.Request(F.COURT_BASE + "/pgj/pgjsearch/searchControllerMain.on", data=json.dumps(body).encode(), headers={
        "User-Agent": F.BROWSER_UA, "Content-Type": "application/json;charset=UTF-8",
        "Accept": "application/json, text/plain, */*", "Referer": f"{F.COURT_BASE}/pgj/index.on",
        "Origin": F.COURT_BASE, "X-Requested-With": "XMLHttpRequest"})
    with s.opener.open(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))["data"]

out = {}
for sgg, page, extra in (("220", 1, {}), ("220", 2, {}), ("590", 1, {"mulStatcd": ""})):
    cond = {k: "" for k in F.SEARCH_KEYS}
    cond.update({"cortAuctnSrchCondCd": "0004602", "notifyLoc": "Y", "pgmId": "PGJ151M01", "rprsAdongSdCd": "41",
                 "rprsAdongSggCd": sgg, "bidBgngYmd": "20261101", "bidEndYmd": "20261212"})
    d = post({"dma_pageInfo": {"pageNo": str(page), "pageSize": "40", "bfPageNo": "", "startRowNo": "", "totalCnt": "", "totalYn": "Y" if page == 1 else "N"},
              "dma_srchGdsDtlSrchInfo": cond})
    rows = d.get("dlt_srchResult") or []
    out[f"{sgg}_{page}"] = {
        "pageInfo": d.get("dma_pageInfo"),
        "stat": dict(collections.Counter(f"{r.get('mulStatcd')}|{r.get('maeAmt') not in ('0', '', None)}" for r in rows)),
        "rows": [{k: r.get(k) for k in ("srnSaNo", "maemulSer", "mulStatcd", "jinstatCd", "maeAmt", "gamevalAmt", "minmaePrice", "yuchalCnt", "maeGiil", "maegyuljGiil", "dspslUsgNm", "sclsUtilCd", "buldNm", "hjguDong", "stopsaGbncd", "remaeordDay")} for r in rows],
        "allkeys": sorted({k for r in rows for k in r}),
    }
Path("probe/result2.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
# retry
