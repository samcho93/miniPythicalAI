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

    # 통합 앱(factory_app): 서비스 간 호출을 보낼 자기 자신 주소. 비우면 http://127.0.0.1:{port}
    port: int = 8000
    peer_url: str = ""

    # 버스: 비우면 프로세스 내부 버스, 설정하면 MQTT (예: mqtt://localhost:1883)
    mqtt_url: str = ""

    # 객체 저장: MINIO_ENDPOINT 를 비우면 로컬 폴더
    object_dir: str = "./data/objects"
    minio_endpoint: str = ""
    minio_root_user: str = ""
    minio_root_password: str = ""
    minio_bucket: str = "factory"

    # 웹 화면(빌드 결과 web/dist). 설정하면 통합 백엔드가 같은 포트에서 화면도 제공(로컬 단일 서버)
    web_dist: str = ""

    # 시뮬레이터
    sim_seed: int = 0
    sim_autostart: bool = False  # true 면 기동 직후 라인을 RUNNING 으로

    # 실제 장비 (HW_MODE=real). 접속 정보는 .env 에만 둡니다.
    plc_host: str = ""
    plc_port: int = 5007
    plc_transport: Literal["direct", "mc"] = "direct"  # sim 에서 mc = 시뮬 PLC 를 MC 프로토콜로 경유
    ur_host: str = ""
    camera_a_index: int = 0
    camera_b_index: int = 1
    # 안전 점검표(docs/commissioning.md)를 통과한 날짜(YYYY-MM-DD). 비어 있으면 real 모드는 읽기 전용.
    safety_checklist_ack: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
