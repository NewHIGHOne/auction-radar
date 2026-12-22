"""공수 지킴이 날씨: MET Norway(노르웨이 기상청, CC BY 4.0) 10일 예보를 지역별로 받아 docs/gongsu/weather.json 에 저장"""
import json, os, time, urllib.request
from datetime import datetime, timedelta, timezone
KST = timezone(timedelta(hours=9))
OUT = os.path.join(os.path.dirname(__file__), '..', 'docs', 'gongsu', 'weather.json')
R = {'평택': (36.99, 127.09), '화성·동탄': (37.20, 127.08), '용인': (37.24, 127.18), '이천': (37.27, 127.44), '수원': (37.26, 127.03),
     '서울': (37.57, 126.98), '인천': (37.46, 126.71), '파주': (37.76, 126.78), '춘천': (37.88, 127.73), '강릉': (37.75, 128.88),
     '천안·아산': (36.81, 127.11), '서산·당진': (36.78, 126.45), '청주': (36.64, 127.49), '대전': (36.35, 127.38), '군산': (35.97, 126.74),
     '전주': (35.82, 127.15), '광주': (35.16, 126.85), '여수·광양': (34.76, 127.66), '목포·영암': (34.81, 126.39), '구미': (36.12, 128.34),
     '대구': (35.87, 128.60), '포항': (36.02, 129.34), '울산': (35.54, 129.31), '부산': (35.18, 129.08), '창원': (35.23, 128.68), '거제·통영': (34.88, 128.62), '제주': (33.50, 126.53)}


def kind(sym):
    for k, n in (('thunder', '천둥비'), ('sleet', '진눈깨비'), ('snow', '눈'), ('rain', '비')):
        if k in sym: return n
    return '맑음' if sym.startswith(('clearsky', 'fair')) else '구름조금' if sym.startswith('partly') else '안개' if sym.startswith('fog') else '흐림'


RANK = ['맑음', '구름조금', '안개', '흐림', '비', '진눈깨비', '눈', '천둥비']


def summarize(ts):
    days, hours = {}, []
    for t in ts:
        at = datetime.fromisoformat(t['time'].replace('Z', '+00:00')).astimezone(KST)
        d, ins = t['data'], t['data']['instant']['details']
        n = d.get('next_1_hours') or d.get('next_6_hours')
        x = days.setdefault(at.strftime('%Y-%m-%d'), {'t': [], 'r': 0.0, 'w': 0.0, 'k': []})
        x['t'].append(ins['air_temperature']); x['w'] = max(x['w'], ins.get('wind_speed', 0))
        if not n: continue
        k = kind(n['summary']['symbol_code']); x['r'] += n['details'].get('precipitation_amount', 0)
        if 'next_1_hours' not in d or 6 <= at.hour <= 19: x['k'].append(k)
        if len(hours) < 30 and 'next_1_hours' in d: hours.append([at.strftime('%Y-%m-%dT%H'), round(ins['air_temperature']), k])
    out = []
    for k, x in days.items():
        if len(x['t']) < 2: continue
        wet = [q for q in x['k'] if RANK.index(q) >= 4]
        dry = [q for q in x['k'] if RANK.index(q) < 4]
        name = max(wet, key=RANK.index) if wet and x['r'] >= .5 else max(set(dry), key=dry.count) if dry else (x['k'] or [hours[-1][2] if hours else '흐림'])[0]
        out.append([k, round(min(x['t'])), round(max(x['t'])), name, round(x['r'], 1), round(x['w'])])
    return {'d': out[:10], 'h': hours}


def main():
    try: old = json.load(open(OUT, encoding='utf-8'))['r']
    except Exception: old = {}
    res, ok = {}, 0
    for n, (la, lo) in R.items():
        try:
            q = urllib.request.Request(f'https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={la}&lon={lo}', headers={'User-Agent': 'gongsu-jikimi/1.0 github.com/NewHIGHOne/auction-radar'})
            res[n] = summarize(json.load(urllib.request.urlopen(q, timeout=30))['properties']['timeseries']); ok += 1
        except Exception as e:
            print(n, '실패', e)
            if n in old: res[n] = old[n]
        time.sleep(.3)
    print('받은 지역', ok, '/', len(R))
    if not ok: raise SystemExit(1)
    json.dump({'at': datetime.now(KST).strftime('%Y-%m-%dT%H:%M'), 'r': res}, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, separators=(',', ':'))


if __name__ == '__main__': main()
