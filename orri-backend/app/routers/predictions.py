from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query

from app.services import prediction_service
from app.core.security import get_current_user_id
from app.core.database import watchlists_col

router = APIRouter(prefix="/predictions", tags=["예측"])


@router.get("/{ticker}")
async def get_prediction(ticker: str, market: Literal["KR", "US"] = Query(...)):
    result = await prediction_service.get_latest_prediction(ticker)
    if result is None:
        # 저장된 예측이 없으면 즉시 생성
        result = await prediction_service.generate_prediction(ticker, market)
    return result


@router.post("/generate")
async def generate_prediction(ticker: str, market: Literal["KR", "US"] = Query(...)):
    result = await prediction_service.generate_prediction(ticker, market)
    return result


@router.get("/watchlist/all")
async def get_watchlist_predictions(user_id: str = Depends(get_current_user_id)):
    items = await watchlists_col.find({"userId": user_id}).to_list(length=200)
    results = []
    for item in items:
        pred = await prediction_service.get_latest_prediction(item["ticker"])
        if pred is None:
            pred = await prediction_service.generate_prediction(item["ticker"], item["market"])
        results.append(pred)
    return {"predictions": results}
