from datetime import datetime
from typing import Optional, List, Literal
from pydantic import BaseModel, EmailStr, Field


# ---------- 인증 ----------
class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8)
    name: str


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    accessToken: str
    refreshToken: str
    tokenType: str = "bearer"


class UserResponse(BaseModel):
    id: str
    email: Optional[str] = None
    name: str
    providers: List[str]


# ---------- 패스키(WebAuthn) ----------
class PasskeyRegisterStartRequest(BaseModel):
    email: EmailStr


class PasskeyRegisterFinishRequest(BaseModel):
    email: EmailStr
    credential: dict  # 클라이언트(navigator.credentials.create 결과)에서 받은 attestation 응답
    deviceName: Optional[str] = "Unknown Device"


class PasskeyLoginStartRequest(BaseModel):
    email: EmailStr


class PasskeyLoginFinishRequest(BaseModel):
    email: EmailStr
    credential: dict  # navigator.credentials.get 결과(assertion)


# ---------- 종목 ----------
class StockSearchResult(BaseModel):
    ticker: str
    name: str
    market: Literal["KR", "US"]


class StockDetail(BaseModel):
    ticker: str
    name: str
    market: Literal["KR", "US"]
    price: float
    changeRate: float
    volume: int
    updatedAt: datetime
    isLive: bool = True  # False면 실시간 연동 실패로 캐시/추정값을 보여주는 상태


class ChartCandle(BaseModel):
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: int


# ---------- 관심종목 / 보유종목 ----------
class WatchlistAddRequest(BaseModel):
    ticker: str
    market: Literal["KR", "US"]


class HoldingAddRequest(BaseModel):
    ticker: str
    market: Literal["KR", "US"]
    quantity: float
    avgPrice: float


# ---------- 예측 ----------
class PredictionResponse(BaseModel):
    ticker: str
    market: Literal["KR", "US"]
    status: Literal["predictable", "unpredictable"]
    prediction: Optional[str] = None
    predictionValue: Optional[float] = None
    confidence: Optional[float] = None
    reasonSummary: Optional[List[str]] = None
    reason: Optional[str] = None
    updatedAt: datetime


# ---------- 알림 ----------
class NotificationResponse(BaseModel):
    id: str
    type: str
    title: str
    message: str
    read: bool
    createdAt: datetime


class NotificationReadRequest(BaseModel):
    notificationIds: List[str]
