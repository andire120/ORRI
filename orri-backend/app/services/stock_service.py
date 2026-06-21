"""
주가 데이터 서비스.

- 미국 주식(market=US): yfinance로 실데이터 연동.
- 국내 주식(market=KR): 네이버증권 모바일 API(naver_finance_service)로 실시간 시세 연동.
  네이버 API가 비공식이라 실패할 수 있으므로, 실패 시 더미 시드 데이터로 안전하게
  폴백하고 "캐시/추정 데이터"임을 알 수 있도록 isLive=False를 함께 반환한다.
  운영 전환 시 한국투자증권 OpenAPI 등 공식 제휴 API로 교체 권장(README 참고).

⚠️ yfinance 레이트리밋(429) 주의:
Yahoo Finance는 짧은 시간에 같은 IP에서 요청이 몰리면 429(Too Many Requests)를
반환하고, 이 경우 한동안(보통 수 분~수십 분) 모든 요청이 계속 실패한다.
RN 검색창처럼 타이핑마다 API를 호출하는 화면에서 특히 쉽게 유발된다.
이를 완화하기 위해 동일 티커에 대해 짧은 TTL(10초) 메모리 캐시를 사용해
중복 호출을 줄인다. 그래도 429가 뜨면 코드 문제가 아니라 Yahoo 쪽 레이트리밋이니
몇 분 기다렸다가 다시 시도해야 한다.
"""
import asyncio
import time
from datetime import datetime, timezone
from typing import List, Literal, Optional

import yfinance as yf

from app.core.database import price_snapshots_col
from app.services import naver_finance_service

# 국내 종목 더미 시드. 네이버 API 실패 시 폴백 + 검색 자동완성 후보로 사용.
_KR_DUMMY_STOCKS = {
    "005930": {"name": "삼성전자", "base_price": 75000},
    "000660": {"name": "SK하이닉스", "base_price": 180000},
    "035420": {"name": "NAVER", "base_price": 210000},
    "035720": {"name": "카카오", "base_price": 45000},
    "207940": {"name": "삼성바이오로직스", "base_price": 850000},
}

_US_NAME_HINTS = {
    "AAPL": "Apple Inc.",
    "MSFT": "Microsoft Corporation",
    "GOOGL": "Alphabet Inc.",
    "TSLA": "Tesla, Inc.",
    "NVDA": "NVIDIA Corporation",
    "AMZN": "Amazon.com, Inc.",
}

# 동일 (ticker, market) 호출 짧은 TTL 캐시. 검색창 타이핑/화면 재진입 시
# yfinance·네이버 API 과다 호출(429 유발)을 줄이기 위함.
_DETAIL_CACHE_TTL_SEC = 10
_detail_cache: dict = {}  # {(ticker, market): (timestamp, detail_dict_or_None)}


def _cache_get(ticker: str, market: str):
    key = (ticker, market)
    cached = _detail_cache.get(key)
    if cached and (time.time() - cached[0]) < _DETAIL_CACHE_TTL_SEC:
        return cached[1]
    return "MISS"


def _cache_set(ticker: str, market: str, value):
    _detail_cache[(ticker, market)] = (time.time(), value)


async def search_stocks(query: str) -> List[dict]:
    query_upper = query.upper()
    results = []

    # 국내: 네이버 검색 API 우선 시도
    naver_results = await naver_finance_service.search_ticker(query)
    if naver_results:
        results.extend(naver_results)
    else:
        # 네이버 검색 실패/빈 결과 시 더미 목록에서 매칭 (티커 또는 종목명 일부)
        for ticker, info in _KR_DUMMY_STOCKS.items():
            if query in ticker or query in info["name"]:
                results.append({"ticker": ticker, "name": info["name"], "market": "KR"})

    # 미국 주식: 힌트 목록 우선 매칭 + yfinance로 실존 여부 확인
    for ticker, name in _US_NAME_HINTS.items():
        if query_upper in ticker or query.lower() in name.lower():
            results.append({"ticker": ticker, "name": name, "market": "US"})

    # 힌트에 없는 티커라도 사용자가 직접 입력했다면 yfinance로 1회 조회 시도.
    # 주의: Python str.isalnum()은 한글 음절도 "영숫자"로 판정하므로 그대로 쓰면
    # 한글 검색어(예: "마이크로소프트")가 매 타이핑마다 yfinance를 호출하게 되어
    # 불필요하게 느려지고 429 위험도 커진다. ASCII 알파벳/숫자인지 명시적으로 확인한다.
    is_ascii_alnum = bool(query_upper) and all(
        ("A" <= c <= "Z") or ("0" <= c <= "9") for c in query_upper
    )
    if not any(r["market"] == "US" for r in results) and is_ascii_alnum and len(query_upper) <= 6:
        try:
            info = await asyncio.to_thread(lambda: yf.Ticker(query_upper).fast_info)
            if info and info.get("lastPrice") is not None:
                results.append({"ticker": query_upper, "name": query_upper, "market": "US"})
        except Exception:
            pass

    return results


async def get_stock_detail(ticker: str, market: Literal["KR", "US"]) -> Optional[dict]:
    cached = _cache_get(ticker, market)
    if cached != "MISS":
        return cached

    if market == "US":
        result = await _get_us_detail(ticker)
    else:
        result = await _get_kr_detail(ticker)

    _cache_set(ticker, market, result)
    return result


async def _get_us_detail(ticker: str) -> Optional[dict]:
    try:
        def _fetch():
            t = yf.Ticker(ticker)
            fi = t.fast_info
            return {
                "price": float(fi["lastPrice"]),
                "prev_close": float(fi["previousClose"]),
                "volume": int(fi.get("lastVolume") or 0),
            }
        # yfinance가 Yahoo 쪽에서 막혀 있으면 내부적으로 오래 걸릴 수 있어
        # 8초 타임아웃을 걸어 화면이 무한정 "불러오는 중"에 머물지 않게 한다.
        data = await asyncio.wait_for(asyncio.to_thread(_fetch), timeout=8.0)
    except Exception:
        return None

    change_rate = 0.0
    if data["prev_close"]:
        change_rate = round((data["price"] - data["prev_close"]) / data["prev_close"] * 100, 2)

    detail = {
        "ticker": ticker,
        "name": _US_NAME_HINTS.get(ticker, ticker),
        "market": "US",
        "price": data["price"],
        "changeRate": change_rate,
        "volume": data["volume"],
        "updatedAt": datetime.now(timezone.utc),
        "isLive": True,
    }
    await _save_snapshot(detail)
    return detail


async def _get_kr_detail(ticker: str) -> Optional[dict]:
    # 1차: 네이버증권 실시간 시세 시도
    quote = await naver_finance_service.get_quote(ticker)
    if quote is not None:
        detail = {
            "ticker": quote["ticker"],
            "name": quote["name"],
            "market": "KR",
            "price": quote["price"],
            "changeRate": quote["changeRate"],
            "volume": quote["volume"],
            "updatedAt": quote["updatedAt"],
            "isLive": True,
        }
        await _save_snapshot(detail)
        return detail

    # 2차 폴백: 더미 시드 + 마지막 캐시된 스냅샷
    info = _KR_DUMMY_STOCKS.get(ticker)
    if not info:
        return None

    last_snapshot = await price_snapshots_col.find_one(
        {"ticker": ticker}, sort=[("timestamp", -1)]
    )
    price = last_snapshot["price"] if last_snapshot else info["base_price"]

    return {
        "ticker": ticker,
        "name": info["name"],
        "market": "KR",
        "price": price,
        "changeRate": last_snapshot["changeRate"] if last_snapshot else 0.0,
        "volume": last_snapshot["volume"] if last_snapshot else 0,
        "updatedAt": datetime.now(timezone.utc),
        "isLive": False,  # 실시간 연동 실패 -> 캐시/추정값임을 클라이언트에 알림
    }


async def _save_snapshot(detail: dict):
    await price_snapshots_col.insert_one({
        "ticker": detail["ticker"],
        "market": detail["market"],
        "price": detail["price"],
        "changeRate": detail["changeRate"],
        "volume": detail["volume"],
        "timestamp": detail["updatedAt"],
    })


async def get_chart_data(ticker: str, market: Literal["KR", "US"], period: str = "1mo", interval: str = "1d") -> List[dict]:
    if market == "US":
        return await _get_us_chart(ticker, period, interval)
    return await _get_kr_chart(ticker)


async def _get_us_chart(ticker: str, period: str, interval: str) -> List[dict]:
    try:
        def _fetch():
            t = yf.Ticker(ticker)
            hist = t.history(period=period, interval=interval)
            return hist
        hist = await asyncio.wait_for(asyncio.to_thread(_fetch), timeout=8.0)
    except Exception:
        return []

    candles = []
    for idx, row in hist.iterrows():
        candles.append({
            "timestamp": idx.to_pydatetime(),
            "open": round(float(row["Open"]), 2),
            "high": round(float(row["High"]), 2),
            "low": round(float(row["Low"]), 2),
            "close": round(float(row["Close"]), 2),
            "volume": int(row["Volume"]),
        })
    return candles


async def _get_kr_chart(ticker: str) -> List[dict]:
    # 네이버증권 일별 시세로 OHLC 근사 캔들 생성 (정밀 시/고/저 아님, 모듈 docstring 참고)
    candles = await naver_finance_service.get_daily_prices(ticker, page_size=60)
    return candles
