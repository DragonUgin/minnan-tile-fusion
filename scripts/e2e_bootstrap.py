#!/usr/bin/env python3
"""E2E 环境准备：独立临时库、临时存储、测试账号与合成模型。

只使用 app.algorithms.synthetic 生成的数据，不读取训练测试素材；
输出 <root>/e2e-context.json 供 Playwright 脚本读取。
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
CONFIG_PATH = PROJECT_ROOT / "configs" / "algorithm.synthetic.example.json"
MODEL_CACHE_DIR = PROJECT_ROOT / "tests" / ".cache" / "synthetic-model"

E2E_ACCOUNTS = {
    "admin": ("root", "root-E2E-2024", "admin"),
    "manager": ("manager1", "manager-E2E-2024", "admin"),
    "reviewer": ("check1", "check-E2E-2024", "reviewer"),
    "user": ("user1", "user-E2E-2024", "user"),
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="E2E 临时根目录")
    return parser.parse_args()


def _build_or_reuse_model() -> Path:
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
    params = generator.generation_params(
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
    manifest = build_dataset_manifest(samples, seed=seed, generator_params=params)
    recognizer = TileRecognizer.build(
        samples, config, model_version="syn-pytest-1", dataset_manifest=manifest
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
    images_dir = MODEL_CACHE_DIR / "samples"
    images_dir.mkdir(parents=True, exist_ok=True)
    for sample in samples:
        if sample.split == "test":
            Image.fromarray(sample.image, mode="RGB").save(
                images_dir / f"{sample.pattern_id}__{sample.variant}.png"
            )
    return MODEL_CACHE_DIR


def _publish_model(admin_id: str, labels: list[str], package_dir: Path) -> None:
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

    settings = get_settings()
    audit = AuditService()
    idempotency = IdempotencyService(settings, audit)
    storage = LocalStorage(settings)
    configs = ConfigService(audit, idempotency)
    models = ModelService(settings, storage, AssetService(), audit, idempotency)
    manifest = json.loads((package_dir / "manifest.json").read_text(encoding="utf-8"))
    document = json.loads(
        canonical_json_bytes(AlgorithmConfig.from_dict(manifest["config"]).to_dict()).decode(
            "utf-8"
        )
    )
    digest = sha256_json(document)

    def actor():
        with SessionLocal() as probe:
            user = probe.get(User, admin_id)
            assert user is not None
            probe.expunge(user)
        return user

    with SessionLocal() as probe:
        existing = probe.scalar(select(ConfigVersion).where(ConfigVersion.sha256 == digest))
        config_id = existing.id if existing else None
    if config_id is None:
        with SessionLocal() as session:
            created = configs.create(
                session,
                actor(),
                "e2e-synthetic",
                f"sha256-{digest[:24]}",
                ConfigDocument.model_validate(document),
                f"e2e-config-{digest[:16]}",
            )
            config_id = str(created.data["id"])
    with SessionLocal() as session:
        configs.validate(session, actor(), config_id, f"e2e-config-validate-{digest[:16]}")
        configs.publish(session, actor(), config_id, f"e2e-config-publish-{digest[:16]}")

    with SessionLocal() as session:
        with session.begin():
            for label in labels:
                if session.scalar(select(Pattern).where(Pattern.code == label)) is None:
                    session.add(
                        Pattern(
                            code=label,
                            name=f"合成图案 {label}",
                            description="E2E 合成几何图案，不对应真实闽南花砖",
                            status="active",
                        )
                    )
            session.flush()

    with SessionLocal() as session:
        with (package_dir / "manifest.json").open("rb") as manifest_stream, (
            package_dir / "arrays.npz"
        ).open("rb") as artifact_stream:
            imported = models.import_package(
                session, actor(), manifest_stream, artifact_stream, "arrays.npz", "e2e-model-import"
            )
        model_id = str(imported.data["id"])
    with SessionLocal() as session:
        models.validate(session, actor(), model_id, "e2e-model-validate")
        models.publish(session, actor(), model_id, "e2e-model-publish")
    with SessionLocal() as probe:
        current = probe.scalar(select(ModelVersion).where(ModelVersion.is_current.is_(True)))
        assert current is not None and current.status == "published"


def main() -> int:
    args = parse_args()
    root = Path(args.root).resolve()
    (root / "db").mkdir(parents=True, exist_ok=True)

    os.environ["APP_ENV"] = "testing"
    os.environ["APP_DATABASE_URL"] = f"sqlite:///{(root / 'db' / 'e2e.db').as_posix()}"
    os.environ["APP_STORAGE_ROOT"] = str(root / "var")
    os.environ["APP_FRONTEND_DIST"] = str(PROJECT_ROOT / "frontend" / "dist")
    os.environ["APP_PBKDF2_ITERATIONS"] = "10000"
    os.environ["APP_MODEL_BUILD_ENABLED"] = "true"
    os.environ["APP_RECOGNITION_QUEUE_SIZE"] = "32"
    os.environ["APP_COOKIE_SECURE"] = "false"

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    from alembic import command
    from alembic.config import Config

    alembic_config = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    alembic_config.set_main_option("prepend_sys_path", str(BACKEND_DIR))
    command.upgrade(alembic_config, "head")

    from sqlalchemy import select

    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.models import User
    from app.services.audit import AuditService
    from app.services.auth import AuthService

    settings = get_settings()
    service = AuthService(settings, AuditService())
    created: dict[str, dict[str, str]] = {}
    with SessionLocal() as session:
        admin = service.create_initial_admin(
            session, E2E_ACCOUNTS["admin"][0], "E2E管理员", E2E_ACCOUNTS["admin"][1]
        )
        for role in ("manager", "reviewer", "user"):
            username, password, role_name = E2E_ACCOUNTS[role]
            service.create_user(session, admin, username, f"E2E{role}", password, role_name, False)
        with session.begin():
            for role, (username, password, _role_name) in E2E_ACCOUNTS.items():
                user = session.scalar(select(User).where(User.username == username))
                assert user is not None
                created[role] = {"username": username, "password": password, "id": user.id}

    package_dir = _build_or_reuse_model()
    manifest = json.loads((package_dir / "manifest.json").read_text(encoding="utf-8"))
    _publish_model(created["admin"]["id"], list(manifest["class_labels"]), package_dir)

    images_dir = package_dir / "samples"
    first_image = sorted(images_dir.glob("syn-*__normal.png"))[0]

    # 基础 E2E 已占用原始合成图；高级 E2E 需要内容唯一，避免同账号内容去重。
    from PIL import Image

    advanced_dir = root / "advanced-images"
    advanced_dir.mkdir(parents=True, exist_ok=True)
    advanced_images: list[str] = []
    for index, source in enumerate(sorted(images_dir.glob("syn-*__normal.png"))[:3]):
        image = Image.open(source).convert("RGB")
        rng = random.Random(f"advanced-e2e-{index}")
        for _ in range(6):
            image.putpixel(
                (rng.randrange(image.width), rng.randrange(image.height)),
                (rng.randrange(256), rng.randrange(256), rng.randrange(256)),
            )
        target = advanced_dir / f"advanced-{index + 1}.png"
        image.save(target)
        advanced_images.append(str(target))

    context = {
        "root": str(root),
        "database_url": settings.database_url,
        "storage_root": str(settings.storage_root),
        "accounts": created,
        "reviewer_id": created["reviewer"]["id"],
        "image_path": str(first_image),
        "images": [
            str(path) for path in sorted(images_dir.glob("syn-*__normal.png"))
        ],
        "advanced_images": advanced_images,
        "labels": list(manifest["class_labels"]),
    }
    (root / "e2e-context.json").write_text(
        json.dumps(context, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({"prepared": True, "root": str(root), "image": str(first_image)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())