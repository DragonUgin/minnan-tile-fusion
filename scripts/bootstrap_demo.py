#!/usr/bin/env python3
"""通过真实服务初始化仅含合成模型与演示账号的本地环境。"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import secrets
import string
import subprocess
import sys
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.algorithms.config import AlgorithmConfig  # noqa: E402
from app.algorithms.dto import (  # noqa: E402
    SYNTHETIC_MODEL_WARNING,
    SYNTHETIC_ONLY_WARNING,
)
from app.algorithms.errors import AlgorithmError  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.errors import AppError  # noqa: E402
from app.core.security import (  # noqa: E402
    normalize_username,
    validate_password,
    validate_username,
)
from app.models import ConfigVersion, ModelVersion, Pattern, User  # noqa: E402
from app.schemas.configs import ConfigDocument  # noqa: E402
from app.services.assets import AssetService  # noqa: E402
from app.services.audit import AuditService  # noqa: E402
from app.services.auth import AuthService  # noqa: E402
from app.services.configs import ConfigService  # noqa: E402
from app.services.idempotency import IdempotencyService  # noqa: E402
from app.services.models import ModelService, resolve_class_pattern_map  # noqa: E402
from app.storage.formats import canonical_json_bytes, sha256_json  # noqa: E402
from app.storage.local import LocalStorage  # noqa: E402

CONFIG_NAME = "synthetic-demo"
DEFAULT_CONFIG = "configs/algorithm.synthetic.example.json"
PASSWORD_ALPHABET = string.ascii_letters + string.digits
PATTERN_NAMES = {
    "syn-rings": "合成几何：同心环",
    "syn-radial": "合成几何：放射纹",
    "syn-grid": "合成几何：网格",
    "syn-checker": "合成几何：棋盘格",
}
PATTERN_DESCRIPTION = "程序化生成的抽象几何图案，仅用于合成演示，不是真实闽南花砖。"


class DemoError(Exception):
    """可安全展示给命令行用户的初始化错误。"""


def _operation_key(action: str, *parts: str) -> str:
    digest = hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()[:24]
    return f"bootstrap-demo:{action}:{digest}"


def _subprocess_environment() -> dict[str, str]:
    environment = os.environ.copy()
    for password_env in (
        "DEMO_ADMIN_PASSWORD",
        "DEMO_REVIEWER_PASSWORD",
        "DEMO_USER_PASSWORD",
    ):
        environment.pop(password_env, None)
    backend = str(PROJECT_ROOT / "backend")
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = backend + os.pathsep + existing if existing else backend
    return environment


def _run_migrations() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "backend/alembic.ini",
            "upgrade",
            "head",
        ],
        cwd=PROJECT_ROOT,
        env=_subprocess_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise DemoError(f"Alembic 迁移失败（退出码 {result.returncode}），详细输出已隐藏")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generate-passwords", action="store_true", help="为缺失账号生成一次性随机密码")
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="算法配置 JSON")
    parser.add_argument(
        "--admin-username",
        default=os.environ.get("DEMO_ADMIN_USERNAME", "admin"),
    )
    parser.add_argument(
        "--reviewer-username",
        default=os.environ.get("DEMO_REVIEWER_USERNAME", "reviewer"),
    )
    parser.add_argument(
        "--user-username",
        default=os.environ.get("DEMO_USER_USERNAME", "user"),
    )
    model_group = parser.add_mutually_exclusive_group()
    model_group.add_argument("--skip-model", action="store_true", help="仅迁移数据库并确保账号")
    model_group.add_argument("--force-new-model", action="store_true", help="即使已有当前模型也训练新版本")
    return parser.parse_args()


def _generate_password() -> str:
    characters = [
        secrets.choice(string.ascii_letters),
        secrets.choice(string.digits),
        *(secrets.choice(PASSWORD_ALPHABET) for _ in range(22)),
    ]
    secrets.SystemRandom().shuffle(characters)
    password = "".join(characters)
    validate_password(password)
    return password


def _ensure_accounts(
    session: Session,
    auth: AuthService,
    args: argparse.Namespace,
) -> tuple[dict[str, User], dict[str, str]]:
    specifications = [
        {"role": "admin", "username": args.admin_username, "display_name": "演示管理员"},
        {"role": "reviewer", "username": args.reviewer_username, "display_name": "演示复核员"},
        {"role": "user", "username": args.user_username, "display_name": "演示用户"},
    ]
    normalized_names: set[str] = set()
    for specification in specifications:
        username = validate_username(str(specification["username"]))
        normalized = normalize_username(username)
        if normalized in normalized_names:
            raise DemoError("admin/reviewer/user 的演示用户名归一化后不能重复")
        normalized_names.add(normalized)
        specification["username"] = username
        specification["normalized"] = normalized

    existing: dict[str, User | None] = {}
    with session.begin():
        for specification in specifications:
            role = str(specification["role"])
            user = session.scalar(
                select(User).where(User.username_norm == str(specification["normalized"]))
            )
            if user is not None and user.role != role:
                raise DemoError(
                    f"账号 {user.username} 已存在但角色不是 {role}；脚本不会修改既有账号角色"
                )
            if user is not None and user.status != "active":
                raise DemoError(
                    f"账号 {user.username} 已存在但未激活；脚本不会修改既有账号状态"
                )
            existing[role] = user

    passwords: dict[str, str] = {}
    generated_roles: set[str] = set()
    try:
        for specification in specifications:
            role = str(specification["role"])
            if existing[role] is not None:
                continue
            username = str(specification["username"])
            password_env = f"DEMO_{role.upper()}_PASSWORD"
            password = os.environ.get(password_env, "")
            if not password:
                if args.generate_passwords:
                    password = _generate_password()
                    generated_roles.add(role)
                else:
                    if not sys.stdin.isatty():
                        raise DemoError(
                            f"创建账号 {username} 需要设置非空 {password_env}，"
                            "或使用 --generate-passwords；非交互环境已停止隐藏输入"
                        )
                    password = getpass.getpass(f"为 {username}（{role}）设置密码：")
                    confirmation = getpass.getpass("请再次输入同一密码：")
                    if password != confirmation:
                        raise DemoError(f"账号 {username} 的两次密码输入不一致")
            try:
                validate_password(password)
            except AppError as exc:
                raise DemoError(f"账号 {username} 的密码不符合要求：{exc.message}") from exc
            passwords[role] = password

        accounts: dict[str, User] = {}
        for specification in specifications:
            role = str(specification["role"])
            user = existing[role]
            if user is None:
                username = str(specification["username"])
                display_name = str(specification["display_name"])
                password = passwords[role]
                if role == "admin":
                    with session.begin():
                        actor = session.scalar(
                            select(User)
                            .where(User.role == "admin", User.status == "active")
                            .order_by(User.created_at, User.id)
                            .limit(1)
                        )
                    if actor is None:
                        auth.create_initial_admin(session, username, display_name, password)
                    else:
                        auth.create_user(
                            session, actor, username, display_name, password, "admin", False
                        )
                else:
                    auth.create_user(
                        session,
                        accounts["admin"],
                        username,
                        display_name,
                        password,
                        role,
                        False,
                    )
                with session.begin():
                    user = session.scalar(
                        select(User).where(User.username_norm == str(specification["normalized"]))
                    )
                if user is None or user.role != role or user.status != "active":
                    raise DemoError(f"创建账号 {username} 后未能读取有效的账号记录")
            accounts[role] = user
        generated_passwords = {role: passwords[role] for role in generated_roles}
        return accounts, generated_passwords
    finally:
        passwords.clear()


def _print_accounts(accounts: dict[str, User], generated_passwords: dict[str, str]) -> None:
    print("演示账号：")
    for role in ("admin", "reviewer", "user"):
        print(f"  {role}: {accounts[role].username}")
    if generated_passwords:
        print("一次性生成密码（仅本次显示，请立即保存）：")
        for role in ("admin", "reviewer", "user"):
            if role in generated_passwords:
                print(f"  {role}: {generated_passwords[role]}")


def _resolve_config_path(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def _normalize_config(document: Any) -> tuple[dict[str, Any], str]:
    if not isinstance(document, dict):
        raise DemoError("算法配置快照必须为 JSON 对象")
    normalized = json.loads(
        canonical_json_bytes(AlgorithmConfig.from_dict(document).to_dict()).decode("utf-8")
    )
    ConfigDocument.model_validate(normalized)
    return normalized, sha256_json(normalized)


def _get_config(session: Session, config_id: str) -> ConfigVersion:
    with session.begin():
        record = session.get(ConfigVersion, config_id)
        if record is not None:
            session.refresh(record)
    if record is None:
        raise DemoError("无法读取演示配置记录")
    return record


def _ensure_config(
    session: Session,
    configs: ConfigService,
    actor: User,
    document: dict[str, Any],
    expected_digest: str,
) -> ConfigVersion:
    with session.begin():
        record = session.scalar(select(ConfigVersion).where(ConfigVersion.sha256 == expected_digest))

    if record is None:
        version = f"sha256-{expected_digest[:24]}"
        result = configs.create(
            session,
            actor,
            CONFIG_NAME,
            version,
            ConfigDocument.model_validate(document),
            _operation_key("config-create", CONFIG_NAME, version, expected_digest),
        )
        record = _get_config(session, str(result.data["id"]))
    else:
        try:
            normalized_existing = AlgorithmConfig.from_dict(record.config_json).to_dict()
        except AlgorithmError as exc:
            raise DemoError("已有同哈希演示配置不是合法 AlgorithmConfig") from exc
        if (
            record.sha256 != expected_digest
            or sha256_json(record.config_json) != expected_digest
            or sha256_json(normalized_existing) != expected_digest
        ):
            raise DemoError("已有演示配置的内容或规范化哈希不一致，拒绝复用")

    if record.status not in {"draft", "validated", "published"}:
        raise DemoError(f"演示配置状态为 {record.status}，不能继续合法发布流程")
    if record.status == "draft":
        configs.validate(
            session,
            actor,
            record.id,
            _operation_key("config-validate", record.id, expected_digest),
        )
    if record.status == "validated":
        configs.publish(
            session,
            actor,
            record.id,
            _operation_key("config-publish", record.id, expected_digest),
        )
    record = _get_config(session, record.id)
    if record.status != "published":
        raise DemoError("演示配置未通过真实 create/validate/publish 流程进入 published 状态")
    return record


def _current_model(session: Session) -> ModelVersion | None:
    with session.begin():
        return session.scalar(select(ModelVersion).where(ModelVersion.is_current.is_(True)))


def _verify_model(
    session: Session,
    models: ModelService,
    record: ModelVersion,
    expected_labels: list[str] | None = None,
) -> None:
    if record.data_origin != "synthetic" or not record.is_synthetic:
        raise DemoError("目标模型不是 synthetic 模型，拒绝将其作为合成演示模型")
    if record.status != "published" or not record.is_current:
        raise DemoError("目标模型未真实处于 published 且 is_current=true 状态")
    validation = record.validation_json
    if not isinstance(validation, dict) or validation.get("valid") is not True:
        raise DemoError("目标模型的 validation_json.valid 不为 true")
    if validation.get("synthetic_warning") != SYNTHETIC_MODEL_WARNING:
        raise DemoError("目标模型记录缺少合成模型警告")
    if not record.model_storage_key or not record.artifact_manifest_hash:
        raise DemoError("目标模型缺少受控模型包或 manifest 哈希")

    manifest, _ = models._load_and_validate_package(
        record.model_storage_key, record.artifact_manifest_hash
    )
    if manifest.get("model_version") != record.version:
        raise DemoError("模型包 manifest 的版本与数据库记录不一致")
    if manifest.get("data_origin") != "synthetic":
        raise DemoError("模型包 manifest 不是 synthetic 数据来源")
    if manifest.get("evaluation_warning") != SYNTHETIC_ONLY_WARNING:
        raise DemoError("模型包 manifest 缺少正确的 SYNTHETIC_ONLY 评估警告")
    if manifest.get("synthetic_warning") != SYNTHETIC_MODEL_WARNING:
        raise DemoError("模型包 manifest 缺少合成模型警告")

    labels = manifest.get("class_labels")
    if (
        not isinstance(labels, list)
        or not labels
        or any(not isinstance(label, str) or not label for label in labels)
        or len(set(labels)) != len(labels)
    ):
        raise DemoError("模型包 manifest 的 class_labels 无效")
    if expected_labels is not None and labels != expected_labels:
        raise DemoError("发布后的模型 class_labels 与训练 manifest 不一致")

    artifact = record.artifact_manifest_json
    if not isinstance(artifact, dict) or artifact.get("manifest") != manifest:
        raise DemoError("数据库未保存与受控模型包一致的完整训练 manifest")
    with session.begin():
        expected_map = resolve_class_pattern_map(session, labels)
    if set(expected_map) != set(labels):
        raise DemoError("class_pattern_map 未完整覆盖模型 class_labels")
    if validation.get("class_pattern_map") != expected_map:
        raise DemoError("validation_json.class_pattern_map 与实时 Pattern 映射不一致")
    if artifact.get("class_pattern_map") != expected_map:
        raise DemoError("artifact_manifest_json.class_pattern_map 与实时 Pattern 映射不一致")


def _train_package(config_path: Path) -> tuple[Path, str, dict[str, Any]]:
    token = uuid4().hex
    requested_version = f"syn-demo-{token}"
    output_root = PROJECT_ROOT / "var" / "models" / "bootstrap-demo" / token
    result = subprocess.run(
        [
            sys.executable,
            str(PROJECT_ROOT / "scripts" / "train_synthetic.py"),
            "--config",
            str(config_path),
            "--output-root",
            str(output_root),
            "--known-classes",
            "4",
            "--unknown-classes",
            "2",
            "--model-version",
            requested_version,
        ],
        cwd=PROJECT_ROOT,
        env=_subprocess_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise DemoError(f"合成模型训练失败（退出码 {result.returncode}），训练日志已隐藏")

    package_dir = output_root / requested_version
    try:
        manifest = json.loads((package_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise DemoError("训练结束后无法读取有效的模型 manifest") from exc
    if not isinstance(manifest, dict):
        raise DemoError("训练 manifest 根节点必须为对象")
    actual_version = manifest.get("model_version")
    if actual_version != requested_version or not isinstance(actual_version, str):
        raise DemoError("训练 manifest 的实际 model_version 与唯一请求版本不一致")
    labels = manifest.get("class_labels")
    if (
        not isinstance(labels, list)
        or len(labels) != 4
        or any(not isinstance(label, str) for label in labels)
        or len(set(labels)) != 4
        or set(labels) != set(PATTERN_NAMES)
    ):
        raise DemoError("训练 manifest 的 class_labels 不是四个唯一的已知合成几何类")
    if (
        manifest.get("data_origin") != "synthetic"
        or manifest.get("evaluation_warning") != SYNTHETIC_ONLY_WARNING
        or manifest.get("synthetic_warning") != SYNTHETIC_MODEL_WARNING
    ):
        raise DemoError("训练 manifest 缺少完整 synthetic 与 SYNTHETIC_ONLY 声明")
    if not isinstance(manifest.get("config"), dict):
        raise DemoError("训练 manifest 缺少完整算法配置快照")
    if not (package_dir / "arrays.npz").is_file():
        raise DemoError("训练模型包缺少 arrays.npz")
    return package_dir, actual_version, manifest


def _ensure_patterns(
    session: Session,
    audit: AuditService,
    actor: User,
    labels: list[str],
) -> None:
    # class_labels 大小写必须精确匹配；仅直接创建 Pattern，Config/Model 状态仍走真实服务。
    with session.begin():
        for label in labels:
            pattern = session.scalar(select(Pattern).where(Pattern.code == label))
            if pattern is not None:
                if pattern.status != "active" or pattern.deleted_at is not None:
                    raise DemoError(f"Pattern {label} 已存在但未激活或已删除")
                continue
            pattern = Pattern(
                code=label,
                name=PATTERN_NAMES[label],
                description=PATTERN_DESCRIPTION,
                status="active",
            )
            session.add(pattern)
            session.flush()
            audit.record(
                session,
                actor,
                "demo.patterns.create",
                "pattern",
                pattern.id,
                details={"code": label, "data_origin": "synthetic"},
            )


def _get_model(session: Session, model_id: str) -> ModelVersion:
    with session.begin():
        record = session.get(ModelVersion, model_id)
        if record is not None:
            session.refresh(record)
    if record is None:
        raise DemoError("无法读取模型记录")
    return record


def _import_validate_publish(
    session: Session,
    models: ModelService,
    actor: User,
    package_dir: Path,
    model_version: str,
    labels: list[str],
) -> ModelVersion:
    with (package_dir / "manifest.json").open("rb") as manifest_stream, (
        package_dir / "arrays.npz"
    ).open("rb") as artifact_stream:
        result = models.import_package(
            session,
            actor,
            manifest_stream,
            artifact_stream,
            "arrays.npz",
            _operation_key("model-import", model_version),
        )
    record = _get_model(session, str(result.data["id"]))
    if record.status != "draft":
        raise DemoError("真实模型导入后未得到 draft 状态")
    models.validate(
        session,
        actor,
        record.id,
        _operation_key("model-validate", record.id, model_version),
    )
    models.publish(
        session,
        actor,
        record.id,
        _operation_key("model-publish", record.id, model_version),
    )
    record = _get_model(session, record.id)
    _verify_model(session, models, record, expected_labels=labels)
    return record


def _print_final(model_summary: str) -> None:
    print(f"模型版本：{model_summary}")
    print("计划访问地址（run-local 默认地址，本脚本未启动服务）：")
    print("  http://127.0.0.1:8000/")
    print("  http://127.0.0.1:8000/api/v1/docs")
    print(f"警告：{SYNTHETIC_ONLY_WARNING}")
    print("警告：合成模型不代表真实效果。")


def main() -> int:
    args = _parse_args()
    _run_migrations()
    settings = get_settings()
    audit = AuditService()
    auth = AuthService(settings, audit)
    from app.db.session import SessionLocal

    with SessionLocal() as session:
        accounts, generated_passwords = _ensure_accounts(session, auth, args)
        try:
            _print_accounts(accounts, generated_passwords)
        finally:
            generated_passwords.clear()
        if args.skip_model:
            _print_final("未变更（--skip-model）")
            return 0

        storage = LocalStorage(settings)
        idempotency = IdempotencyService(settings, audit)
        assets = AssetService()
        models = ModelService(settings, storage, assets, audit, idempotency)
        if not args.force_new_model:
            current = _current_model(session)
            if current is not None:
                if current.status != "published":
                    raise DemoError("is_current=true 的模型不是 published 状态，拒绝自动变更")
                _verify_model(session, models, current)
                _print_final(f"{current.version}（复用当前模型）")
                return 0

        actor = accounts["admin"]
        config_path = _resolve_config_path(args.config)
        package_dir, model_version, manifest = _train_package(config_path)
        document, config_digest = _normalize_config(manifest.get("config"))
        configs = ConfigService(audit, idempotency)
        _ensure_config(session, configs, actor, document, config_digest)
        labels = list(manifest["class_labels"])
        _ensure_patterns(session, audit, actor, labels)
        model = _import_validate_publish(
            session, models, actor, package_dir, model_version, labels
        )
        _print_final(f"{model.version}（新训练并发布）")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except DemoError as exc:
        print(f"演示初始化失败：{exc}", file=sys.stderr)
        sys.exit(1)
    except (AppError, AlgorithmError) as exc:
        print(f"演示初始化失败[{exc.code}]：{exc.message}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("演示初始化已取消。", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:
        print(f"演示初始化失败：{type(exc).__name__}（详细信息已隐藏）", file=sys.stderr)
        sys.exit(1)