from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.database import ensure_indexes
from app.routers import auth, stocks, watchlist, holdings, predictions, notifications, realtime

app = FastAPI(
    title="ORRI API",
    description="국내/미국 주식 정보 및 AI 기반 단기 예측 백엔드",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # 운영 배포 시 React Native 앱 도메인/스킴으로 제한 권장
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def on_startup():
    await ensure_indexes()


@app.get("/health")
async def health_check():
    return {"status": "ok"}


app.include_router(auth.router)
app.include_router(stocks.router)
app.include_router(watchlist.router)
app.include_router(holdings.router)
app.include_router(predictions.router)
app.include_router(notifications.router)
app.include_router(realtime.router)
