from motor.motor_asyncio import AsyncIOMotorClient
from app.core.config import settings

client = AsyncIOMotorClient(settings.mongo_uri)
db = client[settings.mongo_db_name]

# 컬렉션 핸들 (10. DB 설계 초안과 1:1 매칭)
users_col = db["users"]
auth_devices_col = db["auth_devices"]
watchlists_col = db["watchlists"]
holdings_col = db["holdings"]
predictions_col = db["predictions"]
price_snapshots_col = db["price_snapshots"]
notifications_col = db["notifications"]
recent_views_col = db["recent_views"]
oauth_states_col = db["oauth_states"]  # OAuth/패스키 임시 challenge/state 저장용


async def ensure_indexes():
    """앱 시작 시 1회 호출. 중복 방지 및 조회 성능용 인덱스 생성."""
    await users_col.create_index("email", unique=True, sparse=True)
    await auth_devices_col.create_index("credentialId", unique=True)
    await auth_devices_col.create_index("userId")
    await watchlists_col.create_index([("userId", 1), ("ticker", 1)], unique=True)
    await holdings_col.create_index([("userId", 1), ("ticker", 1)], unique=True)
    await predictions_col.create_index([("ticker", 1), ("createdAt", -1)])
    await price_snapshots_col.create_index([("ticker", 1), ("timestamp", -1)])
    await notifications_col.create_index([("userId", 1), ("createdAt", -1)])
    await oauth_states_col.create_index("expiresAt", expireAfterSeconds=0)
