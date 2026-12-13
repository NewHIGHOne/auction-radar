# auction-radar

경기 남부(평택·오산·안성·화성)·강원 춘천 경매·공매 개인 투자용 레이더

- **시세 지도**: 국토부 아파트 매매 실거래가(최근 6개월)를 단지별로 묶어 지도에 표시
- **수익률 계산**: 감정가·유찰 횟수·입찰가·세금·대출을 넣으면 예상 차익과 수익률 계산
- **리스크 점검**: 선순위 임차인·유치권 등 위험 신호 체크 → 참고용 리스크 점수
- **공매**: 온비드 공고 중 관심 지역 공고 목록

## 자동 업데이트

`.github/workflows/update.yml` 이 매일 새벽 3시 17분(한국 시간)에 데이터를 새로 받아 `docs/data/` 에 저장합니다.
인증키는 저장소 Settings → Secrets → Actions 의 `DATA_GO_KR_KEY` 에 있어야 합니다.

## 지역 바꾸기

`config.json` 의 `regions` 에 시군구 이름과 법정동 코드 앞 5자리(`lawdCd`)를 추가하면 됩니다.

> 리스크 점수는 참고용이며 실제 손실 확률이 아닙니다. 입찰 전 권리분석은 직접 확인하거나 전문가 검토를 받으세요.

## 시장 레이더 (코인·주식, 정보 전용)

`docs/market/` — 비트겟 거래대금 상위 코인과 코스피 대형주를 피보나치 위치·프랙탈 지지/저항·거래량 급증·RSI로 정리합니다. 주문 기능은 없고 인증키도 필요 없습니다.

- 업데이트: `.github/workflows/market.yml` 이 2시간마다 `scripts/fetch_market.py` 실행 → `docs/data/market.json`
- 종목·코인 바꾸기: `market_config.json`
- 비트겟이 막히면 바이낸스 공개 시세로, 네이버 차트가 막히면 야후 파이낸스로 자동 대체합니다.

## 카드 레이더 (포켓몬·원피스 박스 리셀 참고용)

`docs/cards/` — 박스별 발매 일정·정가, 이베이 판매가(중간값, 원화 환산)로 계산한 프리미엄·예상 순이익·1주일 변화, 리셀 점수, 일본 직구 관부가세 계산기, 발매 뉴스.

- 업데이트: `.github/workflows/cards.yml` 이 하루 4번 `scripts/fetch_cards.py` 실행 → `docs/data/cards.json`
- 시세 인증키: Settings → Secrets → Actions 에 `EBAY_CLIENT_ID`, `EBAY_CLIENT_SECRET` (이베이 개발자 프로그램 Production 키, 무료). 없으면 발매 일정·정가·뉴스만 표시
- 뉴스: 구글 뉴스 RSS (키 불필요)
- 박스 추가·삭제: `cards_config.json` 의 `products`
- 비공식 API나 로그인 자동화는 쓰지 않습니다 (공식 API만 사용)

## 구매대행 레이더 (1688·타오바오 → 스마트스토어·쿠팡)

`docs/buy/` — 위안 원가로 권장 판매가·건당 순이익·마진율 계산(간이과세 구매대행 기준), 카테고리별 판매 가능 여부(KC·식약처·지재권), 상품 후보 목록(휴대폰에 저장, Claude에게 복사), 구매대행·플랫폼 정책 뉴스.

- 업데이트: `.github/workflows/buy.yml` 이 하루 2번 `scripts/fetch_buy.py` 실행 → `docs/data/buy.json` (환율, 구글 뉴스 RSS — 키 불필요)
