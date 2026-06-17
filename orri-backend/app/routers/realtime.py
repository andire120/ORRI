"""
실시간 WebSocket 라우터.

/ws/prices?tickers=AAPL,005930&market=US,KR
  -> 접속 종목들의 가격을 N초 간격으로 폴링하여 클라이언트로 push.
  주의: 진짜 실시간 틱 데이터가 아니라 yfinance/더미 데이터를 주기적으로
  재조회해 broadcast하는 방식이다(무료 API 한계). 실제 체결 단위 실시간을
  원하면 유료 시세 제공사(틱 단위 스트리밍 API)로 교체해야 한다.

/ws/predictions?tickers=AAPL,005930&market=US,KR
  -> 예측 값을 일정 간격으로 재계산하여 변경 시 push.
"""
import asyncio
import json
from typing import List

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query

from app.services import stock_service, prediction_service

router = APIRouter(tags=["실시간"])

PRICE_POLL_INTERVAL_SEC = 5
PREDICTION_POLL_INTERVAL_SEC = 30


def _parse_pairs(tickers: str, markets: str) -> List[dict]:
    ticker_list = tickers.split(",")
    market_list = markets.split(",")
    if len(market_list) == 1:
        market_list = market_list * len(ticker_list)
    return [{"ticker": t.strip(), "market": m.strip()} for t, m in zip(ticker_list, market_list)]


@router.websocket("/ws/prices")
async def ws_prices(websocket: WebSocket, tickers: str = Query(...), market: str = Query("US")):
    await websocket.accept()
    pairs = _parse_pairs(tickers, market)
    try:
        while True:
            payload = []
            for pair in pairs:
                detail = await stock_service.get_stock_detail(pair["ticker"], pair["market"])
                if detail:
                    payload.append({
                        "ticker": detail["ticker"],
                        "market": detail["market"],
                        "price": detail["price"],
                        "changeRate": detail["changeRate"],
                        "volume": detail["volume"],
                        "updatedAt": detail["updatedAt"].isoformat(),
                    })
            await websocket.send_text(json.dumps({"type": "price_update", "data": payload}))
            await asyncio.sleep(PRICE_POLL_INTERVAL_SEC)
    except WebSocketDisconnect:
        pass


@router.websocket("/ws/predictions")
async def ws_predictions(websocket: WebSocket, tickers: str = Query(...), market: str = Query("US")):
    await websocket.accept()
    pairs = _parse_pairs(tickers, market)
    last_sent = {}
    try:
        while True:
            for pair in pairs:
                result = await prediction_service.generate_prediction(pair["ticker"], pair["market"])
                key = pair["ticker"]
                if last_sent.get(key) != result.get("prediction"):
                    last_sent[key] = result.get("prediction")
                    result_copy = dict(result)
                    result_copy["updatedAt"] = result_copy["updatedAt"].isoformat()
                    await websocket.send_text(json.dumps({"type": "prediction_update", "data": result_copy}))
            await asyncio.sleep(PREDICTION_POLL_INTERVAL_SEC)
    except WebSocketDisconnect:
        pass
