"""내 유튜브 채널들의 공개 영상 조회수를 공개 피드(RSS)에서 모은다. 로그인이나 키를 쓰지 않는다."""
import json,re,time,html,sys,os,urllib.request
from datetime import datetime,timedelta,timezone
P='docs/data/youtube.json'
CH=[('이름 비하인드','인물, 어원','UCUzOik8JpNhDtTFwurzr0zA'),('집에서 생긴 일','동물','UCjyH7uCJUZK_hzwOeNM1U9w'),('살림 실수노트','생활용품','UCQxYrjLBhJ0FVYV9a7qyN5w'),('名前のウラ側','일본어, 인물과 어원','UCbFZDPh5YA70pY6SeFQPViw'),('おるすばん日記','일본어, 동물','UC97-xHT9lHr50CvmJT2EMXw'),('深夜の忘れもの係','일본어, 고양이 애니','UCkEDZcDBePlsEtU_4fAvqpg')]
KEY=os.environ.get('YT_API_KEY','')
KST=timezone(timedelta(hours=9))
def parse(t):
  o=[]
  for e in t.split('<entry>')[1:]:
    g=lambda r:(re.search(r,e) or [0,''])[1]
    v=re.search(r'views="(\d+)"',e)
    if g(r'<yt:videoId>([^<]+)'): o.append({'id':g(r'<yt:videoId>([^<]+)'),'t':html.unescape(g(r'<title>([^<]*)')),'d':g(r'<published>([^<]+)'),'v':int(v[1]) if v else 0})
  return o
def api(c):
  g=lambda p:json.load(urllib.request.urlopen('https://www.googleapis.com/youtube/v3/'+p+'&key='+KEY,timeout=20))
  try:
    ids=[x['contentDetails']['videoId'] for x in g('playlistItems?part=contentDetails&maxResults=50&playlistId=UU'+c[2:])['items']]
    return [{'id':v['id'],'t':v['snippet']['title'],'d':v['snippet']['publishedAt'],'v':int(v['statistics'].get('viewCount',0))} for v in g('videos?part=snippet,statistics&id='+','.join(ids))['items']] if ids else []
  except Exception as e: print(c,'api',type(e).__name__,getattr(e,'code','')) # 열쇠가 기록에 남지 않게 주소는 찍지 않는다
def get(c):
  if KEY: return api(c)
  try:
    r=urllib.request.Request('https://www.youtube.com/feeds/videos.xml?channel_id='+c,headers={'User-Agent':'Mozilla/5.0'})
    t=urllib.request.urlopen(r,timeout=20).read().decode()
    if '<feed' in t: return parse(t)
  except Exception as e: print(c,e)
def collect(ids,rounds=1,wait=20,get=None,sleep=time.sleep):
  """유튜브 공개 피드는 503을 자주 돌려준다. 못 받은 채널만 간격을 두고 다시 묻는다."""
  get=get or globals()['get'];new={i:None for i in ids}
  for k in range(1 if KEY else rounds):
    if k: sleep(wait)
    for i in ids:
      if new[i] is None: new[i]=get(i)
    if all(v is not None for v in new.values()): break
  return new
def merge(old,new,now):
  day=now.strftime('%F');ch={c['id']:c for c in old.get('ch',[])};ok=0;out=[]
  for n,k,i in CH:
    c=ch.get(i,{'id':i,'vids':[],'hist':{}});c.update(n=n,k=k);r=new.get(i)
    if r is not None:
      ok+=1;m={v['id']:v for v in c['vids']};m.update({v['id']:v for v in r});c['vids']=sorted(m.values(),key=lambda v:v['d'],reverse=True)
      c['hist']={} if c.pop('seed',None) else c['hist'];c['at']=now.isoformat(timespec='minutes');c['hist'][day]=sum(v['v'] for v in c['vids']);c['hist']=dict(sorted(c['hist'].items())[-60:])
    out.append(c)
  return {'at':now.isoformat(timespec='minutes') if ok else old.get('at'),'ok':ok,'ch':out}
if __name__=='__main__':
  old=json.load(open(P)) if os.path.exists(P) else {}
  d=merge(old,collect([i for _,_,i in CH]),datetime.now(KST));print('받은 채널',d['ok'],[(c['n'],len(c['vids']),sum(v['v'] for v in c['vids'])) for c in d['ch']])
  if not d['ok']: print('::warning::유튜브 공개 자료를 하나도 받지 못함. 옛 숫자를 그대로 둔다');sys.exit(0)
  json.dump(d,open(P,'w'),ensure_ascii=False,separators=(',',':'))
