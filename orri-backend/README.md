# ORRI Backend

국내/미국 주식 정보 + AI 기반 단기 예측 백엔드. FastAPI + MongoDB + Docker.

## 1. 실행 방법

```bash
cd orri-backend
cp .env.example .env
# .env 파일을 열어 SECRET_KEY, (필요시) KAKAO/GOOGLE 클라이언트 정보 입력

docker compose up --build
```

- API 서버: http://localhost:8000
- Swagger 문서(자동 생성): http://localhost:8000/docs
- 헬스체크: http://localhost:8000/health

MongoDB는 `mongo` 컨테이너로 같이 뜨며 `orri-mongo`라는 이름으로 동작합니다. 데이터는 도커 볼륨(`mongo_data`)에 영구 저장됩니다.

## 2. 폴더 구조

```
orri-backend/
├── app/
│   ├── main.py              # FastAPI 진입점, 라우터 등록
│   ├── core/
│   │   ├── config.py        # .env 환경변수 로드
│   │   ├── database.py      # MongoDB 연결 및 컬렉션, 인덱스
│   │   └── security.py      # JWT 발급/검증, 비밀번호 해시
│   ├── models/
│   │   └── schemas.py       # Pydantic 요청/응답 모델
│   ├── routers/
│   │   ├── auth.py          # 회원가입/로그인/패스키/카카오/구글
│   │   ├── stocks.py        # 종목 검색/상세/차트
│   │   ├── watchlist.py     # 관심종목
│   │   ├── holdings.py      # 보유종목
│   │   ├── predictions.py   # AI 예측
│   │   ├── notifications.py # 알림
│   │   └── realtime.py      # WebSocket (시세/예측 스트리밍)
│   └── services/
│       ├── stock_service.py          # 미국=yfinance, 국내=네이버증권 모바일 API
│       ├── naver_finance_service.py  # 네이버증권 비공식 API 연동 (국내 시세)
│       ├── dart_service.py           # DART OpenAPI 연동 (공시/재무 → 예측 근거)
│       └── prediction_service.py     # 예측 정책 엔진(문서 7장 + DART 근거 통합)
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── .env.example
```

## 3. 기획 문서와의 매칭

| 기획 문서 항목 | 구현 위치 | 비고 |
|---|---|---|
| 9.1 인증 API | `routers/auth.py` | 이메일/PW, 패스키(WebAuthn), 카카오, 구글 모두 실동작 |
| 9.2 종목 API | `routers/stocks.py` | 미국=yfinance 실데이터, 국내=더미(2번 항목 참고) |
| 9.3/9.4 관심종목/보유종목 | `routers/watchlist.py`, `holdings.py` | |
| 9.5 예측 API | `routers/predictions.py` + `services/prediction_service.py` | 7.2 예측불가 조건, 7.4 근거스코어 정책 그대로 규칙기반 구현 |
| 9.6 실시간 API | `routers/realtime.py` | WebSocket, 폴링 방식(5초/30초) |
| 9.7 알림 API | `routers/notifications.py` | 알림 "생성" 트리거는 미구현(조회/읽음처리만) |
| 10. DB 설계 | `core/database.py` | 컬렉션명/필드 문서와 동일하게 매칭 |

## 4. 알아야 할 제약사항 (중요)

1. **국내 시세는 네이버증권 모바일 API(비공식)로 실시간 연동됩니다.** `m.stock.naver.com` 엔드포인트는 네이버가 공식 문서화한 Open API가 아니라 모바일 앱/웹이 내부적으로 쓰는 읽기 전용 엔드포인트입니다. 네이버가 사전 고지 없이 구조를 바꾸면 깨질 수 있고, 이용약관/robots 정책을 직접 검토 후 상업적 운영 여부를 판단해야 합니다(기획 문서 3.2 데이터 원칙 참고). 실패 시 자동으로 더미 시드 데이터로 폴백하며, 이때 응답에 `isLive: false`가 포함되어 클라이언트가 "추정/캐시 데이터"임을 구분할 수 있습니다. 운영 단계에서는 한국투자증권 OpenAPI 등 공식 제휴 API로 교체하는 것이 최종 목표입니다.
2. **국내 차트는 일별 종가 기반 근사치입니다.** 네이버 모바일 API가 정밀한 시가/고가/저가를 안정적으로 제공하지 않아, 종가를 시/고/저에 모두 대입하는 방식으로 캔들을 근사 생성합니다. 정밀 OHLC가 필요하면 공식 제휴 API가 필요합니다.
3. **DART 연동은 선택사항이며 키가 없어도 전체 시스템이 정상 동작합니다.** `.env`의 `DART_API_KEY`를 비워두면 예측 근거에 공시/재무 정보가 빠지고 가격/거래량 근거만으로 평가합니다(에러 없음). 키를 채우면 최근 30일 공시 건수, 전년 대비 매출/영업이익 증감이 자동으로 예측 근거(`reasonSummary`)에 추가됩니다.
4. **DART는 가격 데이터가 아니라 공시/재무 데이터입니다.** 시세 자체는 여전히 네이버증권/yfinance가 담당하고, DART는 "근거를 더 풍부하게 만드는" 보조 신호로만 사용됩니다.
5. **미국 주식은 yfinance(비공식 무료 라이브러리)를 사용합니다.** Yahoo Finance 정책 변경 시 갑자기 끊길 수 있어 상업 서비스라면 유료 API(Polygon, Alpaca 등) 전환을 권장합니다.
6. **AI 예측은 LLM이 아니라 규칙 기반 엔진입니다.** 기획 문서는 "ChatGPT 계열 모델 활용"을 명시했지만, API 키 없이 바로 동작 가능한 버전을 우선 구현했습니다. 최근 추세/거래량/변동성 + (국내는) DART 공시·재무 신호로 근거 스코어를 계산하고, 0.4 미만이면 "예측 불가" 처리합니다(문서 7.4 원칙 그대로). 실제 LLM 연동 시 `app/services/prediction_service.py`의 `_calculate_evidence`/`_calculate_dart_evidence` 부분만 교체하면 나머지 API 계약은 그대로 유지됩니다.
7. **실시간 시세는 WebSocket "폴링" 방식입니다.** 진짜 틱 단위 실시간이 아니라 5초 간격으로 재조회해 push합니다. 네이버 비공식 API에 과도한 요청을 보내면 차단(403) 위험이 있으니 폴링 주기를 함부로 줄이지 마세요.
8. **알림 자동 생성 로직은 없습니다.** "급등락 알림" 등을 실제로 트리거하는 백그라운드 작업(스케줄러)은 1차 범위에서 제외했습니다. 알림 조회/읽음 처리 API만 동작합니다.
9. **카카오/구글 로그인은 클라이언트 ID/Secret 발급이 필요합니다.** `.env`에 입력하지 않으면 해당 로그인은 500 에러를 반환합니다(의도된 동작입니다).
10. **패스키는 도메인(RP ID)에 종속적입니다.** `localhost`로 테스트 가능하지만, 실제 배포 도메인이 생기면 `.env`의 `WEBAUTHN_RP_ID`, `WEBAUTHN_ORIGIN`을 반드시 그 도메인으로 변경해야 합니다. 또한 패스키는 브라우저/모바일 클라이언트에서 `navigator.credentials.create/get`을 호출하는 프론트엔드 코드가 별도로 필요합니다(이 백엔드는 서버 검증 부분만 담당).

## 5. 빠른 동작 테스트 (curl)

```bash
# 회원가입
curl -X POST http://localhost:8000/auth/register \
  -H "Content-Type: application/json" \
  -d '{"email":"test@example.com","password":"password123","name":"테스트"}'

# 로그인
curl -X POST http://localhost:8000/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"test@example.com","password":"password123"}'
# -> accessToken을 응답에서 복사

# 종목 검색
curl "http://localhost:8000/stocks/search?query=AAPL"
curl "http://localhost:8000/stocks/search?query=삼성전자"

# 종목 상세 (인증 필요)
curl "http://localhost:8000/stocks/AAPL?market=US" \
  -H "Authorization: Bearer {accessToken}"
curl "http://localhost:8000/stocks/005930?market=KR" \
  -H "Authorization: Bearer {accessToken}"

# 예측 조회 (국내 종목은 DART 키가 있으면 공시/재무 근거도 함께 표시)
curl "http://localhost:8000/predictions/AAPL?market=US"
curl "http://localhost:8000/predictions/005930?market=KR"
```

## 6. 다음 단계로 직접 해야 할 일

코드와 인프라는 여기까지 동작하도록 만들었습니다. 아래는 본인이 직접 진행해야 하는 항목입니다.

1. **Docker 설치 및 실행**: 로컬 PC(또는 서버)에 Docker Desktop / Docker Engine 설치 후 위 "1. 실행 방법" 그대로 실행.
2. **.env 채우기**: 최소한 `SECRET_KEY`는 임의의 긴 문자열로 변경. 카카오/구글 로그인을 쓰려면 각 콘솔에서 앱 등록 후 발급받은 client_id/secret 입력.
   - 카카오: https://developers.kakao.com
   - 구글: https://console.cloud.google.com
   - DART(공시/재무 근거, 선택): https://opendart.fss.or.kr 회원가입 → 인증키 신청 → `.env`의 `DART_API_KEY`에 입력. 안 넣어도 시세/예측 자체는 정상 동작하고, 예측 근거에서 공시/재무 항목만 빠집니다.
3. **Swagger(`/docs`)에서 전체 API 직접 호출 테스트**: 회원가입 → 로그인 → 토큰 Authorize → 관심종목 추가 → 예측 조회 순으로 확인.
4. **국내 주식 실데이터 연동 여부 결정**: 더미로 계속 갈지, 증권사 API 제휴를 받을지 결정 필요(문서 3.2 데이터 원칙과 직결).
5. **AI 예측 고도화 여부 결정**: 지금의 규칙 기반으로 충분한지, 실제 LLM(OpenAI 등) API 키를 받아서 `prediction_service.py`를 교체할지 결정.
6. **React Native 프론트엔드는 별도 작업**: 이번 산출물은 백엔드 단독입니다. 화면 설계서(문서 6장)에 맞는 RN 앱은 추후 별도로 요청해야 합니다.
7. **운영 배포 시 보안 점검**: CORS `allow_origins=["*"]`를 실제 앱 도메인/스킴으로 제한, `.env`를 git에 올리지 않도록 확인(`.gitignore`에 이미 포함됨).
