from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException

from app.core.database import watchlists_col
from app.core.security import get_current_user_id
from app.models.schemas import WatchlistAddRequest

router = APIRouter(prefix="/watchlist", tags=["관심종목"])


@router.get("")
async def get_watchlist(user_id: str = Depends(get_current_user_id)):
    items = await watchlists_col.find({"userId": user_id}).to_list(length=200)
    for item in items:
        item["_id"] = str(item["_id"])
    return {"items": items}


@router.post("", status_code=201)
async def add_watchlist(payload: WatchlistAddRequest, user_id: str = Depends(get_current_user_id)):
    existing = await watchlists_col.find_one({"userId": user_id, "ticker": payload.ticker})
    if existing:
        raise HTTPException(status_code=400, detail="이미 관심종목에 등록된 종목입니다")

    await watchlists_col.insert_one({
        "userId": user_id,
        "ticker": payload.ticker,
        "market": payload.market,
        "createdAt": datetime.now(timezone.utc),
    })
    return {"message": "관심종목에 추가되었습니다"}


@router.delete("/{ticker}")
async def delete_watchlist(ticker: str, user_id: str = Depends(get_current_user_id)):
    result = await watchlists_col.delete_one({"userId": user_id, "ticker": ticker})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="관심종목에서 찾을 수 없습니다")
    return {"message": "관심종목에서 삭제되었습니다"}
