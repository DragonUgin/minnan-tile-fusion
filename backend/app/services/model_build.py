import io
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.algorithms.config import CONFIG_SCHEMA_VERSION, AlgorithmConfig
from app.algorithms.dataset import SampleRecord, build_dataset_manifest
from app.algorithms.errors import AlgorithmError
from app.algorithms.model_package import canonical_hash
from app.core.config import Settings
from app.core.errors import AppError, bad_request, conflict
from app.models import (
    Asset,
    ConfigVersion,
    ModelDatasetItem,
    ModelVersion,
    Sample,
    SamplePattern,
    User,
)
from app.schemas.models import ModelBuildRequest
from app.services.assets import AssetService
from app.services.audit import AuditService
from app.services.idempotency import IdempotencyService, OperationResult
from app.services.model_gateway import ModelBuildInput, load_model_builder
from app.services.model_serialization import (
    SYNTHETIC_WARNING,
    artifact_manifest_document,
    model_dict,
)
from app.services.models import ModelService
from app.storage.formats import canonical_json_bytes, sha256_json
from app.storage.local import LocalStorage, StoredBinary


@dataclass
class _BuildState:
    """构建流程中跨阶段共享的状态，替代原闭包的 nonlocal 变量。"""

    config_document: dict[str, Any] = field(default_factory=dict)
    asset_keys: dict[str, str] = field(default_factory=dict)
    report_stored: StoredBinary | None = None


class ModelBuildService:
    def __init__(
        self,
        settings: Settings,
        storage: LocalStorage,
        assets: AssetService,
        models: ModelService,
        audit: AuditService,
        idempotency: IdempotencyService,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.assets = assets
        self.models = models
        self.audit = audit
        self.idempotency = idempotency

    def build(self, session: Session, actor: User, request: ModelBuildRequest, key: str) -> OperationResult:
        self._ensure_build_allowed(request)
        state = _BuildState()
        payload = request.model_dump(mode="json")

        def prepare() -> tuple[dict[str, Any], int, str | None, str | None]:
            return self._prepare_build(session, actor, request, state)

        initial = self.idempotency.execute(
            session, actor, "model_build", key, payload, prepare
        )
        if initial.replay:
            return initial
        model_id = initial.data["id"]
        package_key = f"models/{model_id}"
        persisted = False
        try:
            manifest, package_report, arrays_stored = self._build_package(
                model_id,
                package_key,
                request,
                state,
                initial.data["dataset_manifest"],
                initial.data["dataset_manifest_hash"],
            )
            with session.begin():
                data = self._persist_build_result(
                    session,
                    actor,
                    model_id,
                    package_key,
                    request,
                    manifest,
                    package_report,
                    arrays_stored,
                    state.report_stored,
                )
            persisted = True
            self.idempotency.update_response(session, actor, "model_build", key, data, 201)
            return OperationResult(data, 201)
        except Exception as exc:
            error = self._handle_build_failure(
                session,
                actor,
                key,
                model_id,
                package_key,
                state.report_stored,
                persisted,
                exc,
            )
            if error is exc:
                raise
            raise error from exc

    def _ensure_build_allowed(self, request: ModelBuildRequest) -> None:
        if not self.settings.model_build_enabled:
            raise AppError(503, "MODEL_BUILD_DISABLED", "当前部署已关闭模型构建")
        if request.data_origin != "synthetic":
            if not self.settings.real_model_build_enabled:
                raise bad_request(
                    "REAL_DATA_MAPPING_REQUIRED", "真实数据映射与明确放行未齐备，禁止真实构建"
                )
            # 在线请求不携带已确认映射 manifest，按门禁拒绝而不伪造映射。
            raise bad_request(
                "REAL_DATA_MAPPING_REQUIRED",
                "真实构建缺少已确认映射 manifest，仅允许在开发离线脚本或显式配置下运行",
            )

    def _prepare_build(
        self, session: Session, actor: User, request: ModelBuildRequest, state: _BuildState
    ) -> tuple[dict[str, Any], int, str | None, str | None]:
        config, algorithm_config = self._load_build_config(session, request, state)
        self._check_version_guards(session, request)
        samples = self._load_build_samples(session, request)
        records, asset_by_id, sample_by_id = self._build_sample_records(
            session, samples, state
        )
        return self._create_build_record(
            session, actor, request, config, algorithm_config, records, asset_by_id, sample_by_id
        )

    def _load_build_config(
        self, session: Session, request: ModelBuildRequest, state: _BuildState
    ) -> tuple[ConfigVersion, AlgorithmConfig]:
        config = session.get(ConfigVersion, str(request.config_version_id))
        if config is None or config.status != "published":
            raise bad_request("VALIDATION_ERROR", "模型构建必须引用已发布配置")
        algorithm_config = _algorithm_config(config.config_json)
        # tuple/list 仅属容器表示差异，完整性按规范化 JSON 内容判断。
        if config.schema_version != CONFIG_SCHEMA_VERSION or sha256_json(
            algorithm_config.to_dict()
        ) != sha256_json(config.config_json):
            raise bad_request("VALIDATION_ERROR", "模型构建仅接受完整AlgorithmConfig文档")
        state.config_document = config.config_json
        requested_seed = request.seed.get("seed", algorithm_config.vocabulary.seed)
        if requested_seed != algorithm_config.vocabulary.seed:
            raise bad_request("VALIDATION_ERROR", "构建seed由已发布AlgorithmConfig冻结")
        return config, algorithm_config

    @staticmethod
    def _check_version_guards(session: Session, request: ModelBuildRequest) -> None:
        if session.scalar(select(ModelVersion).where(ModelVersion.version == request.version)):
            raise conflict("DUPLICATE_CONTENT", "模型版本已存在")
        if request.parent_model_version_id:
            parent = session.get(ModelVersion, str(request.parent_model_version_id))
            if parent is None or parent.status not in {"validated", "published", "retired"}:
                raise bad_request("VALIDATION_ERROR", "父模型版本不是已验证冻结版本")

    def _load_build_samples(
        self, session: Session, request: ModelBuildRequest
    ) -> list[Sample]:
        statement = select(Sample).where(
            Sample.deleted_at.is_(None), Sample.training_eligible.is_(True)
        )
        if request.data_origin != "mixed":
            statement = statement.where(Sample.data_origin == request.data_origin)
        if request.sample_ids is not None:
            ids = [str(sample_id) for sample_id in request.sample_ids]
            if len(ids) != len(set(ids)):
                raise bad_request("VALIDATION_ERROR", "sample_ids存在重复")
            statement = statement.where(Sample.id.in_(ids))
        samples = list(session.scalars(statement.order_by(Sample.id)).all())
        if not samples:
            raise bad_request("VALIDATION_ERROR", "没有符合构建条件的冻结样本")
        if request.sample_ids is not None and len(samples) != len(request.sample_ids):
            raise bad_request("VALIDATION_ERROR", "部分样本不存在、来源不符或未达训练资格")
        actual_origins = {sample.data_origin for sample in samples}
        actual_origin = next(iter(actual_origins)) if len(actual_origins) == 1 else "mixed"
        if actual_origin != request.data_origin:
            raise bad_request("REAL_DATA_MAPPING_REQUIRED", "实际样本来源与构建声明不一致")
        self._check_isolation(samples)
        return samples

    def _build_sample_records(
        self, session: Session, samples: list[Sample], state: _BuildState
    ) -> tuple[list[SampleRecord], dict[str, Asset], dict[str, Sample]]:
        sample_ids = [sample.id for sample in samples]
        primary_labels = session.scalars(
            select(SamplePattern).where(
                SamplePattern.sample_id.in_(sample_ids),
                SamplePattern.label_role == "primary",
                SamplePattern.confirmation_status == "confirmed",
                SamplePattern.deleted_at.is_(None),
            )
        ).all()
        primary_by_sample = {label.sample_id: label for label in primary_labels}
        assets = session.scalars(
            select(Asset).where(Asset.id.in_([sample.asset_id for sample in samples]))
        ).all()
        asset_by_id = {asset.id: asset for asset in assets}
        sample_by_id = {sample.id: sample for sample in samples}
        records: list[SampleRecord] = []
        for sample in samples:
            primary = primary_by_sample.get(sample.id)
            asset = asset_by_id.get(sample.asset_id)
            if primary is None or asset is None or asset.sha256 != sample.sha256:
                raise bad_request("VALIDATION_ERROR", "样本主标签或资产冻结哈希无效")
            state.asset_keys[sample.id] = asset.storage_key
            records.append(
                SampleRecord(
                    sample_id=sample.id,
                    pattern_id=primary.pattern_id,
                    physical_tile_id=sample.physical_tile_id or "",
                    capture_batch_id=sample.capture_batch_id or "",
                    split=sample.split or "",
                    variant=sample.variant or "normal",
                    data_origin=sample.data_origin,
                    sha256=sample.sha256,
                    is_unknown=False,
                )
            )
        return records, asset_by_id, sample_by_id

    def _create_build_record(
        self,
        session: Session,
        actor: User,
        request: ModelBuildRequest,
        config: ConfigVersion,
        algorithm_config: AlgorithmConfig,
        records: list[SampleRecord],
        asset_by_id: dict[str, Asset],
        sample_by_id: dict[str, Sample],
    ) -> tuple[dict[str, Any], int, str | None, str | None]:
        manifest = build_dataset_manifest(records, seed=algorithm_config.vocabulary.seed)
        dataset_hash = str(manifest["content_hash"])
        model_record = ModelVersion(
            version=request.version,
            parent_model_version_id=str(request.parent_model_version_id)
            if request.parent_model_version_id
            else None,
            status="building",
            algorithm_name="TileRecognizer",
            algorithm_version="pending",
            schema_version="tile-model/v1",
            config_version_id=config.id,
            dataset_manifest_hash=dataset_hash,
            dataset_manifest_json=manifest,
            seed_json=request.seed,
            data_origin=request.data_origin,
            is_synthetic=request.data_origin == "synthetic",
            created_by=actor.id,
        )
        session.add(model_record)
        session.flush()
        for sample_record in records:
            sample = sample_by_id[sample_record.sample_id]
            asset = asset_by_id[sample.asset_id]
            session.add(
                ModelDatasetItem(
                    model_version_id=model_record.id,
                    sample_id=sample_record.sample_id,
                    split=sample_record.split,
                    sample_sha256=sample_record.sha256,
                    asset_sha256=asset.sha256,
                    primary_pattern_id=sample_record.pattern_id,
                    physical_tile_id=sample_record.physical_tile_id,
                    capture_batch_id=sample_record.capture_batch_id,
                    variant=sample_record.variant,
                    dataset_manifest_hash=dataset_hash,
                    source_confirmation_action_id=None,
                )
            )
        self.audit.record(
            session,
            actor,
            "models.build_start",
            "model",
            model_record.id,
            details={"sample_count": len(records), "data_origin": request.data_origin},
        )
        return model_dict(model_record), 202, "model", model_record.id

    def _build_package(
        self,
        model_id: str,
        package_key: str,
        request: ModelBuildRequest,
        state: _BuildState,
        dataset_manifest: Any,
        dataset_manifest_hash: Any,
    ) -> tuple[dict[str, Any], dict[str, Any], StoredBinary]:
        package_dir = self.storage.create_model_directory(package_key)
        builder = load_model_builder()

        def load_sample_asset(sample_id: str) -> bytes:
            return self.storage.read_bytes(
                state.asset_keys[sample_id], self.settings.max_upload_bytes
            )

        output = builder(
            ModelBuildInput(
                model_id=model_id,
                version=request.version,
                config=state.config_document,
                dataset_manifest=dataset_manifest,
                seed=request.seed,
                load_sample_asset=load_sample_asset,
            ),
            package_dir,
        )
        if output.package_dir.resolve() != package_dir.resolve():
            raise bad_request("MODEL_ARTIFACT_INVALID", "构建器返回了非受控模型目录")
        manifest, package_report = self.models._load_and_validate_package(package_key, None)
        if canonical_hash(output.manifest) != package_report["manifest_hash"]:
            raise bad_request("MODEL_ARTIFACT_INVALID", "构建输出manifest与目录包不一致")
        if (
            manifest.get("model_version") != request.version
            or manifest.get("data_origin") != request.data_origin
            or manifest.get("dataset_manifest_hash") != dataset_manifest_hash
        ):
            raise bad_request("MODEL_ARTIFACT_INVALID", "构建模型谱系或数据来源不一致")
        if sha256_json(manifest.get("config")) != sha256_json(state.config_document):
            raise bad_request("MODEL_ARTIFACT_INVALID", "构建模型未冻结指定AlgorithmConfig")
        arrays_info = manifest["artifacts"]["arrays.npz"]
        arrays_stored = StoredBinary(
            storage_key=f"{package_key}/arrays.npz",
            original_filename="arrays.npz",
            byte_size=int(arrays_info["bytes"]),
            sha256=str(arrays_info["sha256"]),
        )
        if output.evaluation_report:
            report = dict(output.evaluation_report)
            if request.data_origin == "synthetic":
                report["synthetic_warning"] = SYNTHETIC_WARNING
            state.report_stored = self.storage.store_binary(
                io.BytesIO(canonical_json_bytes(report)),
                f"{request.version}-evaluation.json",
                "model_report",
                ".json",
                self.settings.max_upload_bytes,
            )
        return manifest, package_report, arrays_stored

    def _persist_build_result(
        self,
        session: Session,
        actor: User,
        model_id: str,
        package_key: str,
        request: ModelBuildRequest,
        manifest: dict[str, Any],
        package_report: dict[str, Any],
        arrays_stored: StoredBinary,
        report_stored: StoredBinary | None,
    ) -> dict[str, Any]:
        manifest_hash = str(package_report["manifest_hash"])
        record = self.models._get(session, model_id)
        if record.status != "building":
            raise conflict("TASK_STATE_CONFLICT", "模型构建状态已变化")
        self.assets.create_binary(
            session,
            actor,
            arrays_stored,
            "model_package",
            "application/octet-stream",
            "NPZ",
            {
                "allow_pickle": False,
                "schema_version": "tile-model/v1",
                "manifest_hash": manifest_hash,
            },
        )
        report_asset = None
        if report_stored:
            report_asset = self.assets.create_binary(
                session,
                actor,
                report_stored,
                "model_report",
                "application/json",
                "JSON",
                {"schema_version": "model-evaluation.v1", "data_origin": request.data_origin},
            )
        record.status = "draft"
        record.algorithm_name = "TileRecognizer"
        record.algorithm_version = str(manifest["algorithm_version"])
        record.schema_version = "tile-model/v1"
        record.dependency_manifest_json = manifest.get("dependencies", {})
        record.thresholds_json = manifest.get("thresholds", {})
        record.seed_json = request.seed
        record.artifact_manifest_hash = manifest_hash
        record.artifact_manifest_json = artifact_manifest_document(manifest, manifest_hash)
        record.model_storage_key = package_key
        record.evaluation_report_asset_id = report_asset.id if report_asset else None
        record.failure_code = None
        record.validation_json = {"status": "draft", "build_check": package_report}
        self.audit.record(session, actor, "models.build_complete", "model", record.id)
        return model_dict(record)

    def _handle_build_failure(
        self,
        session: Session,
        actor: User,
        key: str,
        model_id: str,
        package_key: str,
        report_stored: StoredBinary | None,
        persisted: bool,
        exc: Exception,
    ) -> Exception:
        if persisted:
            return exc
        session.rollback()
        if report_stored:
            self.storage.delete(report_stored.storage_key)
        try:
            self.storage.delete_model_directory(package_key)
        except AppError:
            pass
        if isinstance(exc, AlgorithmError):
            code = "VALIDATION_ERROR" if exc.code == "MODEL_BUILD_FAILED" else exc.code
            details = dict(exc.details)
            if code != exc.code:
                details["algorithm_code"] = exc.code
            error: Exception = bad_request(code, exc.message, details)
        else:
            error = exc
            code = exc.code if isinstance(exc, AppError) else "INTERNAL_ERROR"
        with session.begin():
            record = self.models._get(session, model_id)
            record.status = "failed"
            record.failure_code = code
            record.validation_json = {"valid": False, "error_code": code}
            self.audit.record(
                session,
                actor,
                "models.build_complete",
                "model",
                record.id,
                result="failure",
                error_code=code,
            )
            data = model_dict(record)
        self.idempotency.update_response(session, actor, "model_build", key, data, 200)
        return error

    @staticmethod
    def _check_isolation(samples: list[Sample]) -> None:
        physical: dict[str, str] = {}
        capture: dict[str, str] = {}
        for sample in samples:
            if not sample.split or not sample.physical_tile_id or not sample.capture_batch_id:
                raise bad_request("VALIDATION_ERROR", "训练样本缺少split或隔离字段")
            if sample.physical_tile_id in physical and physical[sample.physical_tile_id] != sample.split:
                raise bad_request("VALIDATION_ERROR", "同一实物跨split，禁止构建")
            if sample.capture_batch_id in capture and capture[sample.capture_batch_id] != sample.split:
                raise bad_request("VALIDATION_ERROR", "同一拍摄批次跨split，禁止构建")
            physical[sample.physical_tile_id] = sample.split
            capture[sample.capture_batch_id] = sample.split


def _algorithm_config(document: dict[str, Any]) -> AlgorithmConfig:
    try:
        return AlgorithmConfig.from_dict(document)
    except AlgorithmError as exc:
        raise bad_request("VALIDATION_ERROR", exc.message, exc.details) from exc