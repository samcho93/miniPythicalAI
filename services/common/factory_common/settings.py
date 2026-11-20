from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """환경변수(.env) 기반 설정. 시크릿은 코드에 두지 않습니다."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # 불변 원칙 1: 기본은 시뮬레이션
    hw_mode: Literal["sim", "real"] = "sim"
    line_id: str = "line1"

    # 미설정 시 Docker 없이도 돌도록 로컬 SQLite 파일을 사용합니다.
    database_url: str = "sqlite:///./factory_dev.db"

    erp_api_url: str = "http://localhost:8001"
    mes_api_url: str = "http://localhost:8002"


@lru_cache
def get_settings() -> Settings:
    return Settings()
