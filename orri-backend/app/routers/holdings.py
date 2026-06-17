from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException

from app.core.database import holdings_col
from app.core.security import get_current_user_id
from app.models.schemas import HoldingAddRequest

router = APIRouter(prefix="/holdings", tags=["보유종목"])


@router.get("")
async def get_holdings(user_id: str = Depends(get_current_user_id)):
    items = await holdings_col.find({"userId": user_id}).to_list(length=200)
    for item in items:
        item["_id"] = str(item["_id"])
    return {"items": items}


@router.post("", status_code=201)
async def add_holding(payload: HoldingAddRequest, user_id: str = Depends(get_current_user_id)):
    now = datetime.now(timezone.utc)
    await holdings_col.update_one(
        {"userId": user_id, "ticker": payload.ticker},
        {"$set": {
            "market": payload.market,
            "quantity": payload.quantity,
            "avgPrice": payload.avgPrice,
            "updatedAt": now,
        }, "$setOnInsert": {"createdAt": now}},
        upsert=True,
    )
    return {"message": "보유종목이 등록되었습니다"}


@router.delete("/{ticker}")
async def delete_holding(ticker: str, user_id: str = Depends(get_current_user_id)):
    result = await holdings_col.delete_one({"userId": user_id, "ticker": ticker})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="보유종목에서 찾을 수 없습니다")
    return {"message": "보유종목에서 삭제되었습니다"}
