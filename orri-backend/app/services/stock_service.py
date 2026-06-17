"""
주가 데이터 서비스.

- 미국 주식(market=US): yfinance로 실데이터 연동.
- 국내 주식(market=KR): 네이버증권 모바일 API(naver_finance_service)로 실시간 시세 연동.
  네이버 API가 비공식이라 실패할 수 있으므로, 실패 시 더미 시드 데이터로 안전하게
  폴백하고 "캐시/추정 데이터"임을 알 수 있도록 isLive=False를 함께 반환한다.
  운영 전환 시 한국투자증권 OpenAPI 등 공식 제휴 API로 교체 권장(README 참고).
"""
import asyncio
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

    # 힌트에 없는 티커라도 사용자가 직접 입력했다면 yfinance로 1회 조회 시도
    if not any(r["market"] == "US" for r in results) and query_upper.isalnum() and len(query_upper) <= 6:
        try:
            info = await asyncio.to_thread(lambda: yf.Ticker(query_upper).fast_info)
            if info and info.get("lastPrice") is not None:
                results.append({"ticker": query_upper, "name": query_upper, "market": "US"})
        except Exception:
            pass

    return results


async def get_stock_detail(ticker: str, market: Literal["KR", "US"]) -> Optional[dict]:
    if market == "US":
        return await _get_us_detail(ticker)
    return await _get_kr_detail(ticker)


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
        data = await asyncio.to_thread(_fetch)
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
        hist = await asyncio.to_thread(_fetch)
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
