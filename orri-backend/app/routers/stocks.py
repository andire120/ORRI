from typing import Literal
from fastapi import APIRouter, HTTPException, Query, Depends

from app.services import stock_service
from app.core.security import get_current_user_id
from app.core.database import recent_views_col
from datetime import datetime, timezone

router = APIRouter(prefix="/stocks", tags=["종목"])


@router.get("/search")
async def search_stocks(query: str = Query(..., min_length=1)):
    results = await stock_service.search_stocks(query)
    return {"results": results}


@router.get("/{ticker}")
async def get_stock_detail(
    ticker: str,
    market: Literal["KR", "US"] = Query(...),
    user_id: str = Depends(get_current_user_id),
):
    detail = await stock_service.get_stock_detail(ticker, market)
    if detail is None:
        if market == "US":
            message = (
                "시세 정보를 가져오지 못했습니다. "
                "Yahoo Finance가 일시적으로 요청을 제한(429) 중일 수 있습니다. "
                "잠시 후 다시 시도해주세요"
            )
        else:
            message = "종목을 찾을 수 없습니다. 티커가 정확한지 확인해주세요"
        raise HTTPException(status_code=404, detail=message)

    await recent_views_col.update_one(
        {"userId": user_id, "ticker": ticker},
        {"$set": {"market": market, "viewedAt": datetime.now(timezone.utc)}},
        upsert=True,
    )
    return detail


@router.get("/{ticker}/chart")
async def get_stock_chart(
    ticker: str,
    market: Literal["KR", "US"] = Query(...),
    period: str = Query("1mo", description="1d, 5d, 1mo, 3mo, 6mo, 1y, 5y (KR은 일별 시세만 지원, 최근 60거래일 고정)"),
    interval: str = Query("1d", description="1m, 5m, 15m, 1h, 1d, 1wk (KR은 1d만 지원)"),
):
    candles = await stock_service.get_chart_data(ticker, market, period, interval)
    if not candles:
        raise HTTPException(
            status_code=503,
            detail="시세 데이터를 가져오지 못했습니다. 잠시 후 다시 시도해주세요",
        )
    return {"ticker": ticker, "market": market, "candles": candles}
