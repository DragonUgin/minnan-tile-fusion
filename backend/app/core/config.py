import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, model_validator

PROJECT_ROOT = Path(__file__).resolve().parents[3]


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key:
            values[key] = value
    return values


def _environment() -> dict[str, str]:
    env_path = Path(os.environ.get("APP_ENV_FILE", str(PROJECT_ROOT / ".env")))
    if not env_path.is_absolute():
        env_path = PROJECT_ROOT / env_path
    values = _read_env_file(env_path)
    values.update({key: value for key, value in os.environ.items() if key.startswith("APP_")})
    return {
        key[4:].lower(): value
        for key, value in values.items()
        if key.startswith("APP_") and key != "APP_ENV_FILE"
    }


class Settings(BaseModel):
    model_config = {"extra": "ignore"}

    env: str = "development"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    database_url: str = "sqlite:///./var/db/app.db"
    storage_root: Path = Path("./var")
    portal_dist: Path = PROJECT_ROOT / "portal"
    clean_backend: str = "v2"
    clean_rollout_percent: int = Field(default=100, ge=0, le=100)
    import_allowlist: dict[str, str] = Field(default_factory=dict)
    library_package: str = ""  # 「花砖库_日期」登记表包目录；花砖库为空时启动自动导入
    max_upload_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    max_image_pixels: int = Field(default=20_000_000, gt=0)
    session_ttl_seconds: int = Field(default=8 * 60 * 60, ge=300)
    pbkdf2_iterations: int = Field(default=600_000, ge=10_000)
    cookie_secure: bool = False
    alpha_background: str = "255,255,255"
    recognition_concurrency: int = Field(default=1, ge=1, le=1)
    recognition_queue_size: int = Field(default=16, ge=1, le=1000)
    annotation_port: int = Field(default=8796, ge=0, le=65535)  # 多砖标注工作台进程内端口，被占用时自动顺延
    model_build_enabled: bool | None = None
    real_model_build_enabled: bool = False
    model_max_upload_bytes: int = Field(default=128 * 1024 * 1024, gt=0)
    model_max_array_bytes: int = Field(default=256 * 1024 * 1024, gt=0)
    database_busy_timeout_ms: int = Field(default=5000, ge=100, le=60_000)

    import_max_files: int = Field(default=5000, ge=1, le=100_000)
    import_validation_ttl_seconds: int = Field(default=3600, ge=60, le=86_400)
    idempotency_ttl_seconds: int = Field(default=7 * 24 * 3600, ge=3600)
    external_review_callback_token: str | None = None
    http_review_enabled: bool = False
    http_review_base_url: str = ""
    http_review_allowed_hosts: list[str] = Field(default_factory=list)
    http_review_connect_timeout_ms: int = Field(default=1000, ge=1, le=120_000)
    http_review_read_timeout_ms: int = Field(default=5000, ge=1, le=600_000)
    http_review_total_timeout_ms: int = Field(default=30_000, ge=1, le=600_000)
    http_review_max_retries: int = Field(default=2, ge=0, le=10)
    http_review_retry_initial_ms: int = Field(default=100, ge=0, le=60_000)
    http_review_retry_max_ms: int = Field(default=1000, ge=0, le=120_000)

    @model_validator(mode="before")
    @classmethod
    def parse_complex_values(cls, values: Any) -> Any:
        if not isinstance(values, dict):
            return values
        parsed = dict(values)
        allowlist = parsed.get("import_allowlist")
        if isinstance(allowlist, str):
            try:
                decoded = json.loads(allowlist or "{}")
            except json.JSONDecodeError as exc:
                raise ValueError("APP_IMPORT_ALLOWLIST must be a JSON object") from exc
            if not isinstance(decoded, dict) or not all(
                isinstance(key, str) and isinstance(value, str) for key, value in decoded.items()
            ):
                raise ValueError("APP_IMPORT_ALLOWLIST must map string keys to paths")
            parsed["import_allowlist"] = decoded

        hosts = parsed.get("http_review_allowed_hosts")
        if hosts is not None:
            decoded_hosts: Any = hosts
            if isinstance(hosts, str):
                text = hosts.strip()
                if not text:
                    decoded_hosts = []
                elif text.startswith(("[", "{")):
                    try:
                        decoded_hosts = json.loads(text)
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            "APP_HTTP_REVIEW_ALLOWED_HOSTS must be a JSON array or comma-separated string"
                        ) from exc
                else:
                    decoded_hosts = text.split(",")
            if not isinstance(decoded_hosts, list) or not all(
                isinstance(item, str) for item in decoded_hosts
            ):
                raise ValueError(
                    "APP_HTTP_REVIEW_ALLOWED_HOSTS must be a JSON array or comma-separated string of hosts"
                )
            parsed["http_review_allowed_hosts"] = [
                item.strip() for item in decoded_hosts if item.strip()
            ]
        return parsed

    @model_validator(mode="after")
    def resolve_paths_and_policy(self) -> "Settings":
        if self.env not in {"development", "testing", "production"}:
            raise ValueError("APP_ENV must be development, testing, or production")
        if self.env == "production" and self.pbkdf2_iterations < 600_000:
            raise ValueError("production PBKDF2 iterations must be at least 600000")
        if self.model_build_enabled is None:
            self.model_build_enabled = self.env != "production"
        self.storage_root = self._absolute(self.storage_root)

        self.portal_dist = self._absolute(self.portal_dist)
        self.import_allowlist = {
            key: str(self._absolute(Path(value))) for key, value in self.import_allowlist.items()
        }
        if self.library_package:
            self.library_package = str(self._absolute(Path(self.library_package)))
        prefix = "sqlite:///"
        if self.database_url.startswith(prefix):
            database_path = self.database_url[len(prefix) :]
            if database_path != ":memory:" and not database_path.startswith("file:"):
                resolved = self._absolute(Path(database_path))
                self.database_url = prefix + resolved.as_posix()
        channels = self.alpha_channels
        if len(channels) != 3:
            raise ValueError("APP_ALPHA_BACKGROUND must contain three integers")
        return self

    @property
    def alpha_channels(self) -> tuple[int, int, int]:
        try:
            values = tuple(int(value.strip()) for value in self.alpha_background.split(","))
        except ValueError as exc:
            raise ValueError("APP_ALPHA_BACKGROUND must contain three integers") from exc
        if len(values) != 3 or any(value < 0 or value > 255 for value in values):
            raise ValueError("APP_ALPHA_BACKGROUND values must be between 0 and 255")
        return values  # type: ignore[return-value]

    @staticmethod
    def _absolute(path: Path) -> Path:
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path.resolve()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(**_environment())
