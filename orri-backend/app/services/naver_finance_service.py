"""
네이버증권 모바일 API 연동 서비스 (국내 주식 실시간 시세).

⚠️ 중요 — 반드시 읽어주세요:
이 모듈이 호출하는 m.stock.naver.com 엔드포인트는 네이버가 공식적으로 문서화하여
배포하는 Open API가 아니라, 네이버 증권 모바일 웹/앱이 내부적으로 사용하는
비공식(읽기 전용) 엔드포인트입니다. 즉:

1. 네이버가 사전 고지 없이 응답 구조나 URL을 바꾸면 이 모듈이 깨질 수 있습니다.
2. 네이버 이용약관/robots 정책을 직접 검토하고, 상업적 운영에 사용하기 전에
   법무 검토를 받는 것을 권장합니다(기획 문서 3.2 데이터 원칙 참고).
3. 운영 단계에서는 한국투자증권 OpenAPI, 키움 Open API 등 공식 제휴 API로
   교체하는 것을 최종 목표로 삼아야 합니다. 이 모듈은 그 전까지의 임시/개발용
   연동입니다.
4. 과도한 요청 빈도(폴링 주기를 너무 짧게 잡는 것)는 차단(403) 위험을 높입니다.
   이 프로젝트의 WebSocket 폴링 주기(기본 5초)를 함부로 줄이지 마세요.

엔드포인트:
- 기본 정보 + 현재가: GET https://m.stock.naver.com/api/stock/{종목코드}/basic
- 통합 시세(전일대비, 등락률 등 포함, 더 상세): GET https://m.stock.naver.com/api/stock/{종목코드}/integration
- 일별 시세(차트용 OHLC 근사): GET https://m.stock.naver.com/api/stock/{종목코드}/price?pageSize=N&page=1
- 종목 검색: GET https://m.stock.naver.com/api/search/{검색어} (autocomplete, 응답 구조 변동성 있음)

응답 필드는 네이버 측 변경에 취약하므로, 이 모듈의 모든 함수는 파싱 실패 시
예외를 삼키고 None/빈 리스트를 반환합니다(상위 stock_service에서 안전하게
'시세 실패'로 처리하도록).
"""
import asyncio
from datetime import datetime, timezone
from typing import List, Optional

import httpx

_BASE_URL = "https://m.stock.naver.com"
_HEADERS = {
    # 모바일 웹 UA로 위장하지 않으면 일부 엔드포인트가 응답을 거부하는 경우가 있어 추가.
    "User-Agent": (
        "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
        "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
    ),
    "Referer": "https://m.stock.naver.com/",
}
_TIMEOUT = httpx.Timeout(5.0, connect=3.0)


async def get_quote(ticker: str) -> Optional[dict]:
    """종목코드(6자리)로 현재가/등락률/거래량 등 통합 시세를 조회한다.
    실패 시 None을 반환한다(서버가 죽지 않도록)."""
    url = f"{_BASE_URL}/api/stock/{ticker}/integration"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, headers=_HEADERS) as client:
            res = await client.get(url)
            if res.status_code != 200:
                return None
            data = res.json()
    except Exception:
        return None

    try:
        deal_trend = data.get("dealTrendInfos", [])
        total_info = data.get("totalInfos", [])
        stock_name = data.get("stockName")

        # totalInfos는 [{code, name, value}, ...] 형태의 리스트로, 거래량 등을 담는다.
        volume = 0
        for info in total_info:
            if info.get("code") == "quant":
                volume = _to_number(info.get("value"))
                break

        # 현재가/전일대비/등락률은 최상위 필드 또는 dealTrendInfos[0]에 존재.
        close_price = _to_number(data.get("closePrice"))
        compare_price = _to_number(data.get("compareToPreviousClosePrice"))
        fluctuation_ratio = _to_number(data.get("fluctuationsRatio"))

        if close_price is None and deal_trend:
            # 최신 체결 정보로 폴백
            latest = deal_trend[0]
            close_price = _to_number(latest.get("closePrice"))

        if close_price is None:
            return None

        return {
            "ticker": ticker,
            "name": stock_name or ticker,
            "price": close_price,
            "changeRate": fluctuation_ratio if fluctuation_ratio is not None else 0.0,
            "changeAmount": compare_price if compare_price is not None else 0.0,
            "volume": int(volume) if volume else 0,
            "updatedAt": datetime.now(timezone.utc),
        }
    except Exception:
        return None


async def get_daily_prices(ticker: str, page_size: int = 60) -> List[dict]:
    """최근 일별 종가 시세를 조회해 OHLC 근사 캔들로 변환한다.
    네이버 모바일 API는 일별 '종가' 위주 데이터를 주므로 시/고/저는 종가로 근사 처리한다.
    정밀한 OHLC가 필요하면 공식 제휴 API로 교체가 필요하다."""
    url = f"{_BASE_URL}/api/stock/{ticker}/price?pageSize={page_size}&page=1"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, headers=_HEADERS) as client:
            res = await client.get(url)
            if res.status_code != 200:
                return []
            rows = res.json()
    except Exception:
        return []

    candles = []
    try:
        for row in rows:
            close = _to_number(row.get("closePrice"))
            if close is None:
                continue
            traded_at = row.get("localTradedAt")  # 'YYYY-MM-DD' 형식
            try:
                ts = datetime.strptime(traded_at[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except Exception:
                continue
            volume = _to_number(row.get("accumulatedTradingVolume")) or 0
            candles.append({
                "timestamp": ts,
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "volume": int(volume),
            })
    except Exception:
        return []

    # 오래된 날짜 순으로 정렬 (네이버는 최신순으로 내려주는 경우가 많음)
    candles.sort(key=lambda c: c["timestamp"])
    return candles


async def search_ticker(query: str) -> List[dict]:
    """종목명/코드로 검색. 비공식 autocomplete 엔드포인트라 실패율이 상대적으로 높을 수 있다."""
    url = f"{_BASE_URL}/api/search/{query}"
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, headers=_HEADERS) as client:
            res = await client.get(url)
            if res.status_code != 200:
                return []
            data = res.json()
    except Exception:
        return []

    results = []
    try:
        stocks = data.get("stocks") or data.get("result", {}).get("stocks") or []
        for s in stocks:
            code = s.get("itemCode") or s.get("code")
            name = s.get("stockName") or s.get("name")
            if code and name:
                results.append({"ticker": code, "name": name, "market": "KR"})
    except Exception:
        return []
    return results


def _to_number(value) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        # "1,234.56" 형태의 콤마 포함 문자열 처리
        return float(str(value).replace(",", "").replace("%", ""))
    except (ValueError, TypeError):
        return None
