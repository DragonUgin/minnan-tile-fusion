"""pytest 全局夹具。

隔离原则：
- 数据库、存储根、模型包全部落在进程级临时目录，绝不触碰 var/db/demo.db、
  var/models 或已发布模型包；
- 测试账号由 fixture 自行创建，不使用生产演示账号及其密码；
- 合成模型只由 app.algorithms.synthetic 生成，不读取训练测试素材。
"""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
CONFIG_PATH = PROJECT_ROOT / "configs" / "algorithm.synthetic.example.json"
MODEL_CACHE_DIR = PROJECT_ROOT / "tests" / ".cache" / "synthetic-model"

if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

_SESSION_ROOT = Path(tempfile.mkdtemp(prefix="minnan-tile-pytest-"))
_DB_PATH = _SESSION_ROOT / "db" / "test.db"
_DB_PATH.parent.mkdir(parents=True, exist_ok=True)

# 必须在导入 app.* 之前写入环境变量：app.db.session 在导入期即创建 engine。
os.environ["APP_ENV"] = "testing"
os.environ["APP_DATABASE_URL"] = f"sqlite:///{_DB_PATH.as_posix()}"
os.environ["APP_STORAGE_ROOT"] = str(_SESSION_ROOT / "var")
os.environ["APP_FRONTEND_DIST"] = str(FRONTEND_DIST)
os.environ["APP_PBKDF2_ITERATIONS"] = "10000"
os.environ["APP_MODEL_BUILD_ENABLED"] = "true"
os.environ["APP_RECOGNITION_QUEUE_SIZE"] = "32"
os.environ["APP_COOKIE_SECURE"] = "false"

ADMIN = ("root", "root-Pass-2024")
MANAGER = ("manager1", "manager-Pass-2024")
REVIEWER = ("check1", "check-Pass-2024")
USER = ("user1", "user-Pass-2024")

ACCOUNTS: dict[str, tuple[str, str]] = {
    "admin": ADMIN,
    "manager": MANAGER,
    "reviewer": REVIEWER,
    "user": USER,
}


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """测试通过后清理临时根目录，保留模型缓存以便重复运行。"""
    if exitstatus == 0:
        shutil.rmtree(_SESSION_ROOT, ignore_errors=True)


@pytest.fixture(scope="session", autouse=True)
def _migrated_database() -> None:
    from alembic import command
    from alembic.config import Config

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    config.set_main_option("prepend_sys_path", str(BACKEND_DIR))
    command.upgrade(config, "head")


def _build_or_reuse_model() -> Path:
    """训练并缓存一份合成模型包；缓存命中时直接复用。"""
    manifest_path = MODEL_CACHE_DIR / "manifest.json"
    if manifest_path.is_file():
        return MODEL_CACHE_DIR

    from PIL import Image

    from app.algorithms import (
        AlgorithmConfig,
        SyntheticDatasetGenerator,
        ThresholdConfig,
        TileRecognizer,
        assert_isolation,
        build_dataset_manifest,
        calibrate_thresholds,
        predict_samples,
    )

    config = AlgorithmConfig.from_json_file(CONFIG_PATH)
    seed = 1234
    generator = SyntheticDatasetGenerator(seed=seed, image_size=192)
    generation_params = generator.generation_params(
        n_known_classes=8,
        n_unknown_classes=2,
        train_tiles=3,
        validation_tiles=1,
        test_tiles=1,
    )
    samples = generator.generate(
        n_known_classes=8,
        n_unknown_classes=2,
        train_tiles=3,
        validation_tiles=1,
        test_tiles=1,
    )
    assert_isolation(samples)
    dataset_manifest = build_dataset_manifest(
        samples, seed=seed, generator_params=generation_params
    )
    recognizer = TileRecognizer.build(
        samples,
        config,
        model_version="syn-pytest-1",
        dataset_manifest=dataset_manifest,
    )
    validation = [sample for sample in samples if sample.split == "validation"]
    calibration = calibrate_thresholds(
        predict_samples(recognizer, validation), far_ceiling=config.thresholds.far_ceiling
    )
    if calibration.best is not None:
        recognizer.set_thresholds(
            ThresholdConfig(
                tau_distance=calibration.best["tau_distance"],
                tau_margin=calibration.best["tau_margin"],
                far_ceiling=config.thresholds.far_ceiling,
                calibration_version="validation-grid/v1",
            )
        )

    MODEL_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    recognizer.save(MODEL_CACHE_DIR)

    # 保存测试集图片，供 API/集成测试复用（与模型同种子生成）。
    images_dir = MODEL_CACHE_DIR / "samples"
    images_dir.mkdir(parents=True, exist_ok=True)
    for sample in samples:
        if sample.split != "test":
            continue
        target = images_dir / f"{sample.pattern_id}__{sample.variant}.png"
        Image.fromarray(sample.image, mode="RGB").save(target)
    return MODEL_CACHE_DIR


@pytest.fixture(scope="session")
def model_bundle(_migrated_database: None) -> dict[str, Any]:
    package_dir = _build_or_reuse_model()
    manifest = json.loads((package_dir / "manifest.json").read_text(encoding="utf-8"))
    return {
        "package_dir": package_dir,
        "manifest": manifest,
        "labels": list(manifest["class_labels"]),
        "images_dir": package_dir / "samples",
    }


@pytest.fixture(scope="session")
def accounts(_migrated_database: None) -> dict[str, dict[str, Any]]:
    from sqlalchemy import select

    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.models import User
    from app.services.audit import AuditService
    from app.services.auth import AuthService

    settings = get_settings()
    service = AuthService(settings, AuditService())
    with SessionLocal() as session:
        admin = service.create_initial_admin(session, ADMIN[0], "测试管理员", ADMIN[1])
        # 系统仅支持 admin/reviewer/user 三种角色；manager1 是第二个管理员账号。
        for role, (username, password) in (
            ("manager", MANAGER),
            ("reviewer", REVIEWER),
            ("user", USER),
        ):
            service.create_user(
                session,
                admin,
                username,
                f"测试{role}",
                password,
                "admin" if role == "manager" else role,
                False,
            )
        with session.begin():
            users = {
                role: session.scalar(select(User).where(User.username == username))
                for role, (username, _password) in ACCOUNTS.items()
            }
        for role, user in users.items():
            assert user is not None, f"账号 {ACCOUNTS[role][0]} 未创建成功"
    return {
        role: {"id": user.id, "username": user.username, "password": ACCOUNTS[role][1]}
        for role, user in users.items()
    }


@pytest.fixture(scope="session")
def published_model(
    model_bundle: dict[str, Any], accounts: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """走真实 import -> validate -> publish 流程发布合成模型。"""
    from sqlalchemy import select

    from app.algorithms.config import AlgorithmConfig
    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.models import ConfigVersion, ModelVersion, Pattern, User
    from app.schemas.configs import ConfigDocument
    from app.services.assets import AssetService
    from app.services.audit import AuditService
    from app.services.configs import ConfigService
    from app.services.idempotency import IdempotencyService
    from app.services.models import ModelService
    from app.storage.formats import canonical_json_bytes, sha256_json
    from app.storage.local import LocalStorage

    def detached_user(user_id: str) -> User:
        with SessionLocal() as probe:
            user = probe.get(User, user_id)
            assert user is not None
            probe.expunge(user)
        return user

    settings = get_settings()
    audit = AuditService()
    idempotency = IdempotencyService(settings, audit)
    storage = LocalStorage(settings)
    assets = AssetService()
    configs = ConfigService(audit, idempotency)
    models = ModelService(settings, storage, assets, audit, idempotency)
    package_dir: Path = model_bundle["package_dir"]
    manifest: dict[str, Any] = model_bundle["manifest"]

    document = json.loads(
        canonical_json_bytes(AlgorithmConfig.from_dict(manifest["config"]).to_dict()).decode(
            "utf-8"
        )
    )
    digest = sha256_json(document)
    admin_id = accounts["admin"]["id"]

    with SessionLocal() as probe:
        existing_config = probe.scalar(
            select(ConfigVersion).where(ConfigVersion.sha256 == digest)
        )
        config_id = existing_config.id if existing_config is not None else None

    if config_id is None:
        with SessionLocal() as session:
            created = configs.create(
                session,
                detached_user(admin_id),
                "pytest-synthetic",
                f"sha256-{digest[:24]}",
                ConfigDocument.model_validate(document),
                f"pytest-config-{digest[:16]}",
            )
            config_id = str(created.data["id"])
    with SessionLocal() as session:
        configs.validate(
            session, detached_user(admin_id), config_id, f"pytest-config-validate-{digest[:16]}"
        )
        configs.publish(
            session, detached_user(admin_id), config_id, f"pytest-config-publish-{digest[:16]}"
        )

    with SessionLocal() as session:
        with session.begin():
            for label in model_bundle["labels"]:
                if session.scalar(select(Pattern).where(Pattern.code == label)) is None:
                    session.add(
                        Pattern(
                            code=label,
                            name=f"合成图案 {label}",
                            description="pytest 合成几何图案，不对应真实闽南花砖",
                            status="active",
                        )
                    )
            session.flush()

    with SessionLocal() as session:
        with (package_dir / "manifest.json").open("rb") as manifest_stream, (
            package_dir / "arrays.npz"
        ).open("rb") as artifact_stream:
            imported = models.import_package(
                session,
                detached_user(admin_id),
                manifest_stream,
                artifact_stream,
                "arrays.npz",
                "pytest-model-import-1",
            )
        model_id = str(imported.data["id"])
    with SessionLocal() as session:
        models.validate(session, detached_user(admin_id), model_id, "pytest-model-validate-1")
        models.publish(session, detached_user(admin_id), model_id, "pytest-model-publish-1")

    with SessionLocal() as probe:
        current = probe.scalar(select(ModelVersion).where(ModelVersion.is_current.is_(True)))
        assert current is not None
        assert current.status == "published"
        model_version_id = current.id

    return {
        "model_id": model_version_id,
        "version": manifest["model_version"],
        "labels": model_bundle["labels"],
        "package_dir": package_dir,
        "images_dir": model_bundle["images_dir"],
    }


@pytest.fixture(scope="session")
def image_factory(published_model: dict[str, Any]):
    """返回按（图案标签, 变体）读取合成测试图片的工厂。"""
    images_dir: Path = published_model["images_dir"]

    def _read(pattern_id: str, variant: str = "normal") -> bytes:
        target = images_dir / f"{pattern_id}__{variant}.png"
        if not target.is_file():
            raise FileNotFoundError(f"缺少合成测试图片: {target}")
        return target.read_bytes()

    return _read


@pytest.fixture(scope="session")
def client():
    """整个测试会话共享一个 TestClient/事件循环。

    BoundedSingleWorker 的 asyncio.Queue 绑定首次使用时的事件循环；
    每个测试新建 TestClient 会切换事件循环，导致识别 worker 永久等待。
    单会话单循环与真实部署一致。
    """
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


class Api:
    """按角色复用同一 TestClient，用显式 Cookie 切换身份。"""

    def __init__(self, http_client, accounts: dict[str, dict[str, Any]]) -> None:
        from app.core.security import SESSION_COOKIE_NAME

        self.http = http_client
        self.cookie_name = SESSION_COOKIE_NAME
        self.tokens: dict[str, str] = {}
        for role, account in accounts.items():
            response = http_client.post(
                "/api/v1/auth/login",
                json={"username": account["username"], "password": account["password"]},
            )
            assert response.status_code == 200, f"{role} 登录失败: {response.text}"
            self.tokens[role] = response.cookies[self.cookie_name]

    def request(self, role: str | None, method: str, path: str, **kwargs):
        headers = dict(kwargs.pop("headers", {}) or {})
        if role is not None:
            headers.setdefault("Cookie", f"{self.cookie_name}={self.tokens[role]}")
        return self.http.request(method, path, headers=headers, **kwargs)

    def get(self, role: str | None, path: str, **kwargs):
        return self.request(role, "GET", path, **kwargs)

    def post(self, role: str | None, path: str, **kwargs):
        return self.request(role, "POST", path, **kwargs)


@pytest.fixture
def api(client, accounts: dict[str, dict[str, Any]]) -> Api:
    return Api(client, accounts)


def unique_image(content: bytes, *, seed: str | None = None) -> bytes:
    """在图像角落写入少量随机像素，使内容哈希唯一但保留主体图案。

    服务端按 (owner, sha256) 去重；同一测试账号复用同一张图会得到去重结果，
    因此需要“新建任务”语义时先调用本函数。
    """
    import random

    from PIL import Image

    image = Image.open(io.BytesIO(content)).convert("RGB")
    rng = random.Random(seed)
    width, height = image.size
    for _ in range(4):
        image.putpixel(
            (rng.randrange(width), rng.randrange(height)),
            (rng.randrange(256), rng.randrange(256), rng.randrange(256)),
        )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def upload_task(
    api: Api,
    role: str,
    content: bytes,
    *,
    filename: str = "tile.png",
    key: str | None = None,
    metadata: str | None = None,
    description: str | None = None,
):
    """创建识别任务并返回响应。key 缺省时随机生成。"""
    import uuid

    headers = {"Idempotency-Key": key or f"test-{uuid.uuid4().hex}"}
    data: dict[str, str] = {}
    if metadata is not None:
        data["client_metadata"] = metadata
    if description is not None:
        data["description"] = description
    return api.post(
        role,
        "/api/v1/tasks",
        files={"file": (filename, content, "image/png")},
        data=data or None,
        headers=headers,
    )