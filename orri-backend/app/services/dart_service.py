"""
DART(전자공시시스템) OpenAPI 연동 서비스.

가격 시세 API가 아니라 "공시/재무" 데이터를 제공한다. 기획 문서 7.4 "근거 요약"에
재무/공시 신호를 추가하기 위해 사용한다(예: 최근 공시 발생, 영업이익 증감 등).

사전 준비 (사용자가 직접 해야 함):
1. https://opendart.fss.or.kr 에서 회원가입 후 '인증키 신청'으로 API KEY 발급
2. .env 파일의 DART_API_KEY 에 발급받은 키 입력
키가 없으면 이 서비스의 모든 함수는 빈 결과를 반환하고 예측 로직은 재무/공시
근거 없이 가격 데이터만으로 평가한다(에러로 죽지 않음).

corp_code(8자리 고유번호) 매핑:
DART API는 종목코드(005930)가 아니라 회사 고유번호(corp_code, 00126380 같은 8자리)를
요구한다. 매핑 정보는 corpCode.xml 한 번 호출로 전체 상장사 목록을 zip으로 받아야
하므로, 최초 1회 받아서 메모리에 캐싱하고 24시간마다 갱신한다.
"""
import asyncio
import io
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional

import httpx

from app.core.config import settings

_BASE_URL = "https://opendart.fss.or.kr/api"
_TIMEOUT = httpx.Timeout(10.0, connect=5.0)

# 메모리 캐시: {종목코드: corp_code}
_corp_code_cache: Dict[str, str] = {}
_corp_code_cache_loaded_at: Optional[datetime] = None
_CACHE_TTL = timedelta(hours=24)
_cache_lock = asyncio.Lock()


def _api_key_configured() -> bool:
    return bool(settings.dart_api_key)


async def _ensure_corp_code_cache():
    global _corp_code_cache, _corp_code_cache_loaded_at

    if not _api_key_configured():
        return

    now = datetime.now(timezone.utc)
    if _corp_code_cache and _corp_code_cache_loaded_at and (now - _corp_code_cache_loaded_at) < _CACHE_TTL:
        return

    async with _cache_lock:
        # 락 획득 사이 다른 코루틴이 이미 채웠는지 재확인
        if _corp_code_cache and _corp_code_cache_loaded_at and (now - _corp_code_cache_loaded_at) < _CACHE_TTL:
            return

        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                res = await client.get(f"{_BASE_URL}/corpCode.xml", params={"crtfc_key": settings.dart_api_key})
                if res.status_code != 200:
                    return
                with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
                    xml_bytes = zf.read("CORPCODE.xml")

            root = ET.fromstring(xml_bytes)
            new_cache: Dict[str, str] = {}
            for item in root.findall("list"):
                stock_code = (item.findtext("stock_code") or "").strip()
                corp_code = (item.findtext("corp_code") or "").strip()
                if stock_code:  # 비상장사는 stock_code가 빈 문자열
                    new_cache[stock_code] = corp_code

            if new_cache:
                _corp_code_cache = new_cache
                _corp_code_cache_loaded_at = now
        except Exception:
            # 캐시 갱신 실패 시 기존 캐시(있다면) 유지, 없으면 빈 상태 유지
            return


async def get_corp_code(ticker: str) -> Optional[str]:
    if not _api_key_configured():
        return None
    await _ensure_corp_code_cache()
    return _corp_code_cache.get(ticker)


async def get_recent_disclosures(ticker: str, days: int = 30) -> List[dict]:
    """최근 N일간 공시 목록을 조회한다. API 키가 없거나 매핑 실패 시 빈 리스트."""
    if not _api_key_configured():
        return []

    corp_code = await get_corp_code(ticker)
    if not corp_code:
        return []

    end_date = datetime.now(timezone.utc)
    start_date = end_date - timedelta(days=days)

    params = {
        "crtfc_key": settings.dart_api_key,
        "corp_code": corp_code,
        "bgn_de": start_date.strftime("%Y%m%d"),
        "end_de": end_date.strftime("%Y%m%d"),
        "page_no": "1",
        "page_count": "20",
    }

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            res = await client.get(f"{_BASE_URL}/list.json", params=params)
            if res.status_code != 200:
                return []
            data = res.json()
    except Exception:
        return []

    if data.get("status") != "000":
        # 000=정상, 013=조회된 데이터 없음 등. 정상이 아니면 빈 리스트로 처리.
        return []

    disclosures = []
    for item in data.get("list", []):
        disclosures.append({
            "title": item.get("report_nm", ""),
            "date": item.get("rcept_dt", ""),
            "receiptNo": item.get("rcept_no", ""),
        })
    return disclosures


async def get_latest_financial_summary(ticker: str, year: Optional[int] = None) -> Optional[dict]:
    """가장 최근 사업연도 재무 요약(매출/영업이익 전년 대비 증감)을 조회한다.
    분기 보고서까지 세밀하게 다루지 않고 사업보고서(reprt_code=11011) 기준
    단순 비교만 수행한다. 데이터가 없으면 None."""
    if not _api_key_configured():
        return None

    corp_code = await get_corp_code(ticker)
    if not corp_code:
        return None

    target_year = year or (datetime.now(timezone.utc).year - 1)

    params = {
        "crtfc_key": settings.dart_api_key,
        "corp_code": corp_code,
        "bsns_year": str(target_year),
        "reprt_code": "11011",  # 사업보고서
        "fs_div": "CFS",  # 연결재무제표
    }

    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            res = await client.get(f"{_BASE_URL}/fnlttSinglAcntAll.json", params=params)
            if res.status_code != 200:
                return None
            data = res.json()
    except Exception:
        return None

    if data.get("status") != "000":
        return None

    revenue_current = revenue_prev = operating_profit_current = operating_profit_prev = None
    for item in data.get("list", []):
        account_nm = item.get("account_nm", "")
        if account_nm == "매출액":
            revenue_current = _to_number(item.get("thstrm_amount"))
            revenue_prev = _to_number(item.get("frmtrm_amount"))
        elif account_nm == "영업이익":
            operating_profit_current = _to_number(item.get("thstrm_amount"))
            operating_profit_prev = _to_number(item.get("frmtrm_amount"))

    if revenue_current is None and operating_profit_current is None:
        return None

    return {
        "year": target_year,
        "revenueCurrent": revenue_current,
        "revenuePrev": revenue_prev,
        "operatingProfitCurrent": operating_profit_current,
        "operatingProfitPrev": operating_profit_prev,
    }


def _to_number(value) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", ""))
    except (ValueError, TypeError):
        return None
