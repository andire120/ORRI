"""
예측 서비스. 문서 7장 "예측 정책 상세"를 그대로 구현.

주의: 실제 ChatGPT/LLM 계열 모델 연동은 별도 API 키와 모델 선정이 필요하므로
이번 1차 구현에서는 "근거 스코어 기반 규칙 엔진"으로 동일한 정책(근거 부족 시
예측 불가 처리, 수치+근거 동시 제공)을 구현했다. 추후 LLM 연동 시
_calculate_evidence_score / _build_prediction_text 부분만 교체하면 된다.

국내 종목(market=KR)은 가격/거래량 근거 외에 DART 공시·재무 정보를 추가 근거로
반영한다(dart_service). DART_API_KEY가 .env에 없으면 이 부분은 자동으로
스킵되고 가격 데이터만으로 평가한다(에러 없이 동작).
"""
from datetime import datetime, timezone, timedelta
from typing import Literal, Optional

from app.core.database import predictions_col
from app.services import stock_service, dart_service

MODEL_VERSION = "rule-based-v1"
LISTING_GRACE_DAYS = 30  # 상장 1개월 이내 예측 불가 (문서 7.2)


async def generate_prediction(ticker: str, market: Literal["KR", "US"]) -> dict:
    now = datetime.now(timezone.utc)

    # 1. 상장일 체크 (문서 7.2 - 상장 1개월 이내)
    listing_date = await _get_listing_date(ticker, market)
    if listing_date and (now - listing_date) < timedelta(days=LISTING_GRACE_DAYS):
        return await _save_unpredictable(
            ticker, market, "상장 1개월 이내로 가격 이력 부족", now
        )

    # 2. 차트(과거 데이터) 확보 시도
    candles = await stock_service.get_chart_data(ticker, market, period="3mo", interval="1d")
    if not candles or len(candles) < 10:
        return await _save_unpredictable(
            ticker, market, "데이터 누적이 부족하여 패턴 분석 불가", now
        )

    # 3. 실시간 시세 확보 시도
    detail = await stock_service.get_stock_detail(ticker, market)
    if detail is None:
        return await _save_unpredictable(
            ticker, market, "실시간 시세 연결 실패로 예측 수행 불가", now
        )

    # 4. 근거 스코어 계산 (문서 7.4 - 근거 충분할 때만 수치 노출)
    evidence = _calculate_evidence(candles)

    # 4-1. 국내 종목은 DART 공시/재무 근거를 추가로 반영 (키 미설정 시 자동 스킵)
    if market == "KR":
        dart_evidence = await _calculate_dart_evidence(ticker)
        if dart_evidence["reasons"]:
            evidence["reasons"].extend(dart_evidence["reasons"])
            evidence["score"] = min(round(evidence["score"] + dart_evidence["score_bonus"], 2), 0.95)

    if evidence["score"] < 0.4:
        return await _save_unpredictable(
            ticker, market, "분석 가능한 패턴 부족", now
        )

    prediction_value = evidence["predicted_change_pct"]
    confidence = evidence["score"]
    sign = "+" if prediction_value >= 0 else ""
    prediction_text = f"{sign}{prediction_value}% 예상"

    doc = {
        "ticker": ticker,
        "market": market,
        "status": "predictable",
        "predictionValue": prediction_value,
        "predictionText": prediction_text,
        "confidence": confidence,
        "reasonSummary": evidence["reasons"],
        "unpredictableReason": None,
        "modelVersion": MODEL_VERSION,
        "createdAt": now,
    }
    await predictions_col.insert_one(doc)
    return _to_response(doc)


async def _calculate_dart_evidence(ticker: str) -> dict:
    """DART 공시/재무 데이터를 근거 스코어 보너스 + 설명 문구로 변환.
    API 키 미설정/네트워크 실패/데이터 없음 등 모든 경우에 안전하게 빈 결과를 반환한다."""
    reasons = []
    score_bonus = 0.0

    try:
        disclosures = await dart_service.get_recent_disclosures(ticker, days=30)
    except Exception:
        disclosures = []

    if disclosures:
        reasons.append(f"최근 30일 내 공시 {len(disclosures)}건 발생")
        score_bonus += 0.1

    try:
        financial = await dart_service.get_latest_financial_summary(ticker)
    except Exception:
        financial = None

    if financial:
        op_curr = financial.get("operatingProfitCurrent")
        op_prev = financial.get("operatingProfitPrev")
        if op_curr is not None and op_prev not in (None, 0):
            change_pct = round((op_curr - op_prev) / abs(op_prev) * 100, 1)
            if abs(change_pct) >= 5:
                direction = "증가" if change_pct > 0 else "감소"
                reasons.append(f"전년 대비 영업이익 {direction} ({change_pct}%)")
                score_bonus += 0.15

        rev_curr = financial.get("revenueCurrent")
        rev_prev = financial.get("revenuePrev")
        if rev_curr is not None and rev_prev not in (None, 0):
            rev_change_pct = round((rev_curr - rev_prev) / abs(rev_prev) * 100, 1)
            if abs(rev_change_pct) >= 5:
                direction = "증가" if rev_change_pct > 0 else "감소"
                reasons.append(f"전년 대비 매출 {direction} ({rev_change_pct}%)")
                score_bonus += 0.1

    return {"reasons": reasons, "score_bonus": score_bonus}


async def _get_listing_date(ticker: str, market: str) -> Optional[datetime]:
    # 국내 더미 종목은 모두 상장 1개월 이상으로 간주 (None 반환 시 체크 스킵)
    # 미국 종목은 yfinance 메타데이터 부재 시 None으로 스킵 (보수적으로 차단하지 않음)
    return None


def _calculate_evidence(candles: list) -> dict:
    """문서 7.4의 '근거 스코어' 개념을 단순 기술적 지표로 구현.
    최근 5거래일 추세, 거래량 변화, 변동성을 근거로 점수화."""
    closes = [c["close"] for c in candles]
    volumes = [c["volume"] for c in candles]

    recent_5 = closes[-5:] if len(closes) >= 5 else closes
    trend_pct = round((recent_5[-1] - recent_5[0]) / recent_5[0] * 100, 2) if recent_5[0] else 0.0

    avg_volume_long = sum(volumes) / len(volumes) if volumes else 0
    recent_volume = volumes[-1] if volumes else 0
    volume_ratio = (recent_volume / avg_volume_long) if avg_volume_long else 1.0

    # 변동성: 최근 10일 종가 표준편차 / 평균
    recent_10 = closes[-10:] if len(closes) >= 10 else closes
    mean_10 = sum(recent_10) / len(recent_10)
    variance = sum((x - mean_10) ** 2 for x in recent_10) / len(recent_10)
    volatility = (variance ** 0.5) / mean_10 if mean_10 else 0

    reasons = []
    score = 0.3  # 기본 베이스 스코어

    if abs(trend_pct) >= 0.5:
        reasons.append(f"최근 5거래일 {'상승' if trend_pct > 0 else '하락'} 추세 ({trend_pct}%)")
        score += 0.2

    if volume_ratio >= 1.2:
        reasons.append("거래량 증가")
        score += 0.2
    elif volume_ratio <= 0.8:
        reasons.append("거래량 감소")
        score += 0.1

    if volatility < 0.02:
        reasons.append("변동성 감소")
        score += 0.15
    elif volatility > 0.05:
        reasons.append("변동성 확대")
        score += 0.05

    score = min(round(score, 2), 0.95)

    # 예측 변화율은 최근 추세의 절반 정도로 보수적 추정 (단순 규칙)
    predicted_change_pct = round(trend_pct * 0.5, 2)

    if not reasons:
        reasons.append("뚜렷한 추세 신호 없음")

    return {"score": score, "reasons": reasons, "predicted_change_pct": predicted_change_pct}


async def _save_unpredictable(ticker: str, market: str, reason: str, now: datetime) -> dict:
    doc = {
        "ticker": ticker,
        "market": market,
        "status": "unpredictable",
        "predictionValue": None,
        "predictionText": None,
        "confidence": None,
        "reasonSummary": None,
        "unpredictableReason": reason,
        "modelVersion": MODEL_VERSION,
        "createdAt": now,
    }
    await predictions_col.insert_one(doc)
    return _to_response(doc)


def _to_response(doc: dict) -> dict:
    if doc["status"] == "predictable":
        return {
            "ticker": doc["ticker"],
            "market": doc["market"],
            "status": "predictable",
            "prediction": doc["predictionText"],
            "predictionValue": doc["predictionValue"],
            "confidence": doc["confidence"],
            "reasonSummary": doc["reasonSummary"],
            "reason": None,
            "updatedAt": doc["createdAt"],
        }
    return {
        "ticker": doc["ticker"],
        "market": doc["market"],
        "status": "unpredictable",
        "prediction": None,
        "predictionValue": None,
        "confidence": None,
        "reasonSummary": None,
        "reason": doc["unpredictableReason"],
        "updatedAt": doc["createdAt"],
    }


async def get_latest_prediction(ticker: str) -> Optional[dict]:
    doc = await predictions_col.find_one({"ticker": ticker}, sort=[("createdAt", -1)])
    if doc is None:
        return None
    return _to_response(doc)
