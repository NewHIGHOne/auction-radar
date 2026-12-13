"""구매대행 레이더 데이터 (정보 전용, 키 불필요).

환율: frankfurter.app(유럽중앙은행) → 막히면 open.er-api.com (1위안·1달러가 몇 원인지)
뉴스: 구글 뉴스 RSS — 구매대행·플랫폼 정책 변경 소식
결과: docs/data/buy.json
"""
import html
import json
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


def main():
    prev = {}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            prev = {}
    cny, usd = rates(prev)
    data = {"updated": datetime.now(KST).isoformat(timespec="minutes"), "cny": cny, "usd": usd,
            "news": news() or prev.get("news", []), "errors": errors[:20]}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"1위안={cny}원 1달러={usd}원, 뉴스 {len(data['news'])}건, 오류 {len(errors)}건")


if __name__ == "__main__":
    main()
