from fastapi import APIRouter, Depends

from app.core.database import notifications_col
from app.core.security import get_current_user_id
from app.models.schemas import NotificationReadRequest
from bson import ObjectId

router = APIRouter(prefix="/notifications", tags=["알림"])


@router.get("")
async def get_notifications(user_id: str = Depends(get_current_user_id)):
    items = await notifications_col.find({"userId": user_id}).sort("createdAt", -1).to_list(length=100)
    for item in items:
        item["_id"] = str(item["_id"])
    return {"items": items}


@router.post("/read")
async def mark_read(payload: NotificationReadRequest, user_id: str = Depends(get_current_user_id)):
    ids = [ObjectId(i) for i in payload.notificationIds]
    result = await notifications_col.update_many(
        {"_id": {"$in": ids}, "userId": user_id},
        {"$set": {"read": True}},
    )
    return {"updatedCount": result.modified_count}
