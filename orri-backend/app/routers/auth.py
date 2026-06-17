import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
from bson import ObjectId
from fastapi import APIRouter, HTTPException, status, Depends
from webauthn import (
    generate_registration_options,
    verify_registration_response,
    generate_authentication_options,
    verify_authentication_response,
    options_to_json,
)
from webauthn.helpers.structs import (
    PublicKeyCredentialDescriptor,
    AuthenticatorSelectionCriteria,
    UserVerificationRequirement,
    RegistrationCredential,
    AuthenticationCredential,
)
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url

from app.core.config import settings
from app.core.database import users_col, auth_devices_col, oauth_states_col
from app.core.security import (
    hash_password,
    verify_password,
    create_access_token,
    create_refresh_token,
    get_current_user_id,
)
from app.models.schemas import (
    RegisterRequest,
    LoginRequest,
    TokenResponse,
    UserResponse,
    PasskeyRegisterStartRequest,
    PasskeyRegisterFinishRequest,
    PasskeyLoginStartRequest,
    PasskeyLoginFinishRequest,
)

router = APIRouter(prefix="/auth", tags=["인증"])


def _serialize_user(doc) -> UserResponse:
    return UserResponse(
        id=str(doc["_id"]),
        email=doc.get("email"),
        name=doc.get("name", ""),
        providers=doc.get("providers", []),
    )


# ===================== 이메일/비밀번호 =====================

@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest):
    existing = await users_col.find_one({"email": payload.email})
    if existing:
        raise HTTPException(status_code=400, detail="이미 가입된 이메일입니다")

    now = datetime.now(timezone.utc)
    doc = {
        "email": payload.email,
        "passwordHash": hash_password(payload.password),
        "name": payload.name,
        "providers": ["local"],
        "createdAt": now,
        "updatedAt": now,
    }
    result = await users_col.insert_one(doc)
    doc["_id"] = result.inserted_id
    return _serialize_user(doc)


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest):
    user = await users_col.find_one({"email": payload.email})
    if not user or "passwordHash" not in user:
        raise HTTPException(status_code=401, detail="이메일 또는 비밀번호가 올바르지 않습니다")
    if not verify_password(payload.password, user["passwordHash"]):
        raise HTTPException(status_code=401, detail="이메일 또는 비밀번호가 올바르지 않습니다")

    user_id = str(user["_id"])
    return TokenResponse(
        accessToken=create_access_token(user_id),
        refreshToken=create_refresh_token(user_id),
    )


@router.get("/me", response_model=UserResponse)
async def get_me(user_id: str = Depends(get_current_user_id)):
    user = await users_col.find_one({"_id": ObjectId(user_id)})
    if not user:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다")
    return _serialize_user(user)


# ===================== 패스키 (WebAuthn) =====================
# 흐름: /register/start -> 브라우저/앱에서 navigator.credentials.create() 실행
#       -> /register/finish 로 결과 전송하여 서버에 공개키 저장
#       로그인은 동일하게 start/finish 2단계로 진행

@router.post("/passkey/register/start")
async def passkey_register_start(payload: PasskeyRegisterStartRequest):
    user = await users_col.find_one({"email": payload.email})
    if not user:
        # 패스키만으로 신규 가입도 허용
        now = datetime.now(timezone.utc)
        result = await users_col.insert_one({
            "email": payload.email,
            "name": payload.email.split("@")[0],
            "providers": [],
            "createdAt": now,
            "updatedAt": now,
        })
        user = await users_col.find_one({"_id": result.inserted_id})

    user_id_bytes = str(user["_id"]).encode("utf-8")

    options = generate_registration_options(
        rp_id=settings.webauthn_rp_id,
        rp_name=settings.webauthn_rp_name,
        user_id=user_id_bytes,
        user_name=payload.email,
        user_display_name=user.get("name", payload.email),
        authenticator_selection=AuthenticatorSelectionCriteria(
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )

    # challenge를 서버에 임시 저장 (5분 만료)
    await oauth_states_col.update_one(
        {"_id": f"passkey_reg_{payload.email}"},
        {"$set": {
            "challenge": bytes_to_base64url(options.challenge),
            "expiresAt": datetime.now(timezone.utc) + timedelta(minutes=5),
        }},
        upsert=True,
    )

    return json.loads(options_to_json(options))


@router.post("/passkey/register/finish", response_model=TokenResponse)
async def passkey_register_finish(payload: PasskeyRegisterFinishRequest):
    state = await oauth_states_col.find_one({"_id": f"passkey_reg_{payload.email}"})
    if not state:
        raise HTTPException(status_code=400, detail="패스키 등록 세션이 만료되었습니다. 다시 시도해주세요")

    user = await users_col.find_one({"email": payload.email})
    if not user:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다")

    try:
        credential = RegistrationCredential.parse_raw(json.dumps(payload.credential))
        verification = verify_registration_response(
            credential=credential,
            expected_challenge=base64url_to_bytes(state["challenge"]),
            expected_rp_id=settings.webauthn_rp_id,
            expected_origin=settings.webauthn_origin,
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"패스키 등록 검증 실패: {e}")

    await auth_devices_col.insert_one({
        "userId": user["_id"],
        "credentialId": bytes_to_base64url(verification.credential_id),
        "publicKey": bytes_to_base64url(verification.credential_public_key),
        "signCount": verification.sign_count,
        "deviceName": payload.deviceName,
        "createdAt": datetime.now(timezone.utc),
    })

    providers = set(user.get("providers", []))
    providers.add("passkey")
    await users_col.update_one({"_id": user["_id"]}, {"$set": {"providers": list(providers)}})
    await oauth_states_col.delete_one({"_id": f"passkey_reg_{payload.email}"})

    user_id = str(user["_id"])
    return TokenResponse(
        accessToken=create_access_token(user_id),
        refreshToken=create_refresh_token(user_id),
    )


@router.post("/passkey/login/start")
async def passkey_login_start(payload: PasskeyLoginStartRequest):
    user = await users_col.find_one({"email": payload.email})
    if not user:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다")

    devices = await auth_devices_col.find({"userId": user["_id"]}).to_list(length=20)
    if not devices:
        raise HTTPException(status_code=400, detail="등록된 패스키가 없습니다")

    allow_credentials = [
        PublicKeyCredentialDescriptor(id=base64url_to_bytes(d["credentialId"])) for d in devices
    ]

    options = generate_authentication_options(
        rp_id=settings.webauthn_rp_id,
        allow_credentials=allow_credentials,
        user_verification=UserVerificationRequirement.PREFERRED,
    )

    await oauth_states_col.update_one(
        {"_id": f"passkey_login_{payload.email}"},
        {"$set": {
            "challenge": bytes_to_base64url(options.challenge),
            "expiresAt": datetime.now(timezone.utc) + timedelta(minutes=5),
        }},
        upsert=True,
    )

    return json.loads(options_to_json(options))


@router.post("/passkey/login/finish", response_model=TokenResponse)
async def passkey_login_finish(payload: PasskeyLoginFinishRequest):
    state = await oauth_states_col.find_one({"_id": f"passkey_login_{payload.email}"})
    if not state:
        raise HTTPException(status_code=400, detail="패스키 로그인 세션이 만료되었습니다. 다시 시도해주세요")

    user = await users_col.find_one({"email": payload.email})
    if not user:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다")

    try:
        credential = AuthenticationCredential.parse_raw(json.dumps(payload.credential))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"잘못된 인증 응답 형식: {e}")

    device = await auth_devices_col.find_one({"credentialId": bytes_to_base64url(credential.raw_id)})
    if not device:
        raise HTTPException(status_code=400, detail="등록되지 않은 패스키입니다")

    try:
        verification = verify_authentication_response(
            credential=credential,
            expected_challenge=base64url_to_bytes(state["challenge"]),
            expected_rp_id=settings.webauthn_rp_id,
            expected_origin=settings.webauthn_origin,
            credential_public_key=base64url_to_bytes(device["publicKey"]),
            credential_current_sign_count=device.get("signCount", 0),
        )
    except Exception as e:
        raise HTTPException(status_code=401, detail=f"패스키 인증 실패: {e}")

    await auth_devices_col.update_one(
        {"_id": device["_id"]}, {"$set": {"signCount": verification.new_sign_count}}
    )
    await oauth_states_col.delete_one({"_id": f"passkey_login_{payload.email}"})

    user_id = str(user["_id"])
    return TokenResponse(
        accessToken=create_access_token(user_id),
        refreshToken=create_refresh_token(user_id),
    )


# ===================== 카카오 OAuth =====================
# 흐름: 클라이언트가 카카오 인가코드 받음 -> /auth/oauth/kakao 로 code 전달
#       -> 서버가 토큰 교환 + 사용자 정보 조회 -> 자체 JWT 발급

async def _upsert_oauth_user(provider: str, provider_user_id: str, email: Optional[str], name: str):
    user = await users_col.find_one({f"oauth.{provider}.id": provider_user_id})
    now = datetime.now(timezone.utc)
    if user:
        return user

    # 이메일이 동일한 기존 계정이 있으면 연동, 없으면 신규 생성
    if email:
        existing = await users_col.find_one({"email": email})
        if existing:
            providers = set(existing.get("providers", []))
            providers.add(provider)
            await users_col.update_one(
                {"_id": existing["_id"]},
                {"$set": {f"oauth.{provider}.id": provider_user_id, "providers": list(providers), "updatedAt": now}},
            )
            return await users_col.find_one({"_id": existing["_id"]})

    result = await users_col.insert_one({
        "email": email,
        "name": name,
        "providers": [provider],
        "oauth": {provider: {"id": provider_user_id}},
        "createdAt": now,
        "updatedAt": now,
    })
    return await users_col.find_one({"_id": result.inserted_id})


@router.get("/oauth/kakao/url")
async def kakao_login_url():
    """프론트엔드가 이 URL로 사용자를 리다이렉트시켜 카카오 동의 화면을 띈다."""
    if not settings.kakao_client_id:
        raise HTTPException(status_code=500, detail="KAKAO_CLIENT_ID가 설정되지 않았습니다 (.env 확인)")
    state = secrets.token_urlsafe(16)
    await oauth_states_col.update_one(
        {"_id": f"kakao_state_{state}"},
        {"$set": {"expiresAt": datetime.now(timezone.utc) + timedelta(minutes=10)}},
        upsert=True,
    )
    url = (
        "https://kauth.kakao.com/oauth/authorize"
        f"?client_id={settings.kakao_client_id}"
        f"&redirect_uri={settings.kakao_redirect_uri}"
        f"&response_type=code&state={state}"
    )
    return {"url": url}


@router.post("/oauth/kakao", response_model=TokenResponse)
async def kakao_login(code: str, state: Optional[str] = None):
    if state:
        valid = await oauth_states_col.find_one({"_id": f"kakao_state_{state}"})
        if not valid:
            raise HTTPException(status_code=400, detail="유효하지 않은 state입니다")
        await oauth_states_col.delete_one({"_id": f"kakao_state_{state}"})

    async with httpx.AsyncClient() as client:
        token_res = await client.post(
            "https://kauth.kakao.com/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": settings.kakao_client_id,
                "client_secret": settings.kakao_client_secret,
                "redirect_uri": settings.kakao_redirect_uri,
                "code": code,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        if token_res.status_code != 200:
            raise HTTPException(status_code=400, detail=f"카카오 토큰 발급 실패: {token_res.text}")
        kakao_access_token = token_res.json()["access_token"]

        profile_res = await client.get(
            "https://kapi.kakao.com/v2/user/me",
            headers={"Authorization": f"Bearer {kakao_access_token}"},
        )
        if profile_res.status_code != 200:
            raise HTTPException(status_code=400, detail="카카오 사용자 정보 조회 실패")
        profile = profile_res.json()

    kakao_id = str(profile["id"])
    kakao_account = profile.get("kakao_account", {})
    email = kakao_account.get("email")
    name = kakao_account.get("profile", {}).get("nickname", f"kakao_{kakao_id}")

    user = await _upsert_oauth_user("kakao", kakao_id, email, name)
    user_id = str(user["_id"])
    return TokenResponse(
        accessToken=create_access_token(user_id),
        refreshToken=create_refresh_token(user_id),
    )


# ===================== 구글 OAuth =====================

@router.get("/oauth/google/url")
async def google_login_url():
    if not settings.google_client_id:
        raise HTTPException(status_code=500, detail="GOOGLE_CLIENT_ID가 설정되지 않았습니다 (.env 확인)")
    state = secrets.token_urlsafe(16)
    await oauth_states_col.update_one(
        {"_id": f"google_state_{state}"},
        {"$set": {"expiresAt": datetime.now(timezone.utc) + timedelta(minutes=10)}},
        upsert=True,
    )
    url = (
        "https://accounts.google.com/o/oauth2/v2/auth"
        f"?client_id={settings.google_client_id}"
        f"&redirect_uri={settings.google_redirect_uri}"
        "&response_type=code&scope=openid%20email%20profile"
        f"&state={state}"
    )
    return {"url": url}


@router.post("/oauth/google", response_model=TokenResponse)
async def google_login(code: str, state: Optional[str] = None):
    if state:
        valid = await oauth_states_col.find_one({"_id": f"google_state_{state}"})
        if not valid:
            raise HTTPException(status_code=400, detail="유효하지 않은 state입니다")
        await oauth_states_col.delete_one({"_id": f"google_state_{state}"})

    async with httpx.AsyncClient() as client:
        token_res = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "grant_type": "authorization_code",
                "client_id": settings.google_client_id,
                "client_secret": settings.google_client_secret,
                "redirect_uri": settings.google_redirect_uri,
                "code": code,
            },
        )
        if token_res.status_code != 200:
            raise HTTPException(status_code=400, detail=f"구글 토큰 발급 실패: {token_res.text}")
        google_access_token = token_res.json()["access_token"]

        profile_res = await client.get(
            "https://www.googleapis.com/oauth2/v2/userinfo",
            headers={"Authorization": f"Bearer {google_access_token}"},
        )
        if profile_res.status_code != 200:
            raise HTTPException(status_code=400, detail="구글 사용자 정보 조회 실패")
        profile = profile_res.json()

    google_id = profile["id"]
    email = profile.get("email")
    name = profile.get("name", f"google_{google_id}")

    user = await _upsert_oauth_user("google", google_id, email, name)
    user_id = str(user["_id"])
    return TokenResponse(
        accessToken=create_access_token(user_id),
        refreshToken=create_refresh_token(user_id),
    )
