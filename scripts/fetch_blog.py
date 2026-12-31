"""내 티스토리 블로그 첫 화면에 공개된 방문자 수를 읽어 날마다 적는다."""
import json,re,os,time,urllib.request
from datetime import datetime,timedelta,timezone
P='docs/data/blog.json';U='https://myblog63979.tistory.com/'
UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0 Safari/537.36 yuna-stats-bot/1.0'
def parse(t):
  m=re.search(r'class="[^"]*box-visit.*?</(?:div|section)>\s*</(?:div|section)>|class="[^"]*box-visit.{0,900}',t,re.S)
  s=re.sub(r'\s+',' ',re.sub(r'<[^>]+>',' ',m[0])) if m else ''
  g=lambda k:int(re.search(k+r'\s*:?\s*([\d,]+)',s)[1].replace(',',''))
  return {'total':g('Total'),'today':g('Today'),'yday':g('Yesterday')}
if __name__=='__main__':
  now=datetime.now(timezone(timedelta(hours=9)));old=json.load(open(P)) if os.path.exists(P) else {'hist':{}}
  d=None
  for k in range(1):
    if k: time.sleep(15)
    try:
      r=urllib.request.urlopen(urllib.request.Request(U,headers={'User-Agent':UA,'Accept':'text/html','Accept-Language':'ko-KR'}),timeout=25);t=r.read().decode();print(r.url,len(t),'box-visit' in t);i=t.find('box-visit');print(repr(t[i-60:i+500]));d=parse(t);break
    except Exception as e: print('다시',type(e).__name__,getattr(e,'code',''),getattr(e,'reason',''))
  if not d: print('::warning::블로그 방문자 수를 읽지 못함. 옛 숫자를 그대로 둔다');raise SystemExit(0)
  h=old['hist'];h[now.strftime('%F')]=d['total'];d['hist']=dict(sorted(h.items())[-60:]);d['at']=now.isoformat(timespec='minutes');print(d['total'],d['today'])
  json.dump(d,open(P,'w'),separators=(',',':'))
