from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    secret_key: str = "dev-secret-key-change-me"
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 30

    mongo_uri: str = "mongodb://localhost:27017"
    mongo_db_name: str = "orri"

    webauthn_rp_id: str = "localhost"
    webauthn_rp_name: str = "ORRI"
    webauthn_origin: str = "http://localhost:8000"

    kakao_client_id: str = ""
    kakao_client_secret: str = ""
    kakao_redirect_uri: str = "http://localhost:8000/auth/oauth/kakao/callback"

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/auth/oauth/google/callback"

    dart_api_key: str = ""


settings = Settings()
