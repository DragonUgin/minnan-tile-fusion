import hashlib
import io
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, BinaryIO

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, bad_request, conflict, not_found
from app.core.security import ensure_utc, isoformat, utc_now
from app.models import (
    Pattern,
    PatternAlias,
    Sample,
    SampleImportBatch,
    SampleImportIssue,
    User,
)
from app.repositories.common import paginate
from app.schemas.samples import ImportValidateRequest, MappingEntry, SampleLabelInput
from app.services.assets import AssetService
from app.services.audit import AuditService
from app.services.idempotency import IdempotencyService, OperationResult
from app.services.sample_mapping import MappingRow, SampleMappingParser
from app.services.samples import SampleService
from app.storage.formats import sha256_json
from app.storage.local import LocalStorage, StoredImage


@dataclass
class IssueData:
    severity: str
    code: str
    message: str
    row_number: int | None = None
    relative_path: str | None = None
    field: str | None = None


# 映射 metadata 允许字段与数据来源枚举，集中命名避免重复字面量。
_METADATA_KEYS = frozenset({"data_origin", "note"})
_DATA_ORIGINS = frozenset({"synthetic", "real", "mixed"})
_DEFAULT_DATA_ORIGIN = "real"
_MAX_NOTE_LENGTH = 512


@dataclass
class _RowValidationState:
    """逐行校验阶段累积的索引与结果，以显式参数传递而非全局可变状态。"""

    mapped_paths: set[str] = field(default_factory=set)
    row_paths: dict[str, int] = field(default_factory=dict)
    physical_splits: dict[str, str] = field(default_factory=dict)
    capture_splits: dict[str, str] = field(default_factory=dict)
    hash_paths: dict[str, list[str]] = field(default_factory=dict)
    valid_items: list[dict[str, Any]] = field(default_factory=list)


class SampleImportService:
    def __init__(
        self,
        settings: Settings,
        storage: LocalStorage,
        assets: AssetService,
        samples: SampleService,
        audit: AuditService,
        idempotency: IdempotencyService,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.assets = assets
        self.samples = samples
        self.audit = audit
        self.idempotency = idempotency
        self.parser = SampleMappingParser()

    def upload_mapping(
        self,
        session: Session,
        actor: User,
        stream: BinaryIO,
        filename: str | None,
        mapping_format: str,
        idempotency_key: str,
    ) -> OperationResult:
        stored = self.storage.store_binary(
            stream,
            filename,
            "sample_mapping",
            ".csv" if mapping_format == "csv" else ".json",
            self.settings.max_upload_bytes,
        )
        try:
            data = self.storage.read_bytes(stored.storage_key, self.settings.max_upload_bytes)
            self.parser.parse(data, mapping_format)
            payload = {"mapping_format": mapping_format}

            def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
                asset = self.assets.create_binary(
                    session,
                    actor,
                    stored,
                    "sample_mapping",
                    "text/csv" if mapping_format == "csv" else "application/json",
                    mapping_format.upper(),
                    {"schema_version": "sample-mapping.v1"},
                )
                self.audit.record(
                    session, actor, "sample_imports.mapping_upload", "asset", asset.id
                )
                return {
                    "mapping_asset_id": asset.id,
                    "sha256": asset.sha256,
                    "byte_size": asset.byte_size,
                    "mapping_format": mapping_format,
                    "schema_version": "sample-mapping.v1",
                }, 201, "asset", asset.id

            result = self.idempotency.execute(
                session,
                actor,
                "sample_mapping_upload",
                idempotency_key,
                payload,
                handler,
                stored.sha256,
            )
            if result.replay:
                self.storage.delete(stored.storage_key)
            return result
        except Exception:
            self.storage.delete(stored.storage_key)
            raise

    def validate(
        self, session: Session, actor: User, request: ImportValidateRequest
    ) -> dict[str, Any]:
        mapping_data = self._read_mapping_data(session, request)
        rows, issues = self._parse_mapping_rows(mapping_data, request)
        scan = self.storage.scan_source(request.source_root_key)
        issues.extend(self._source_scan_issues(scan))
        inspections, source_snapshot = self._inspect_source_files(request, scan, issues)
        pattern_by_code, pattern_by_alias = self._pattern_index(session)
        state = _RowValidationState()
        self._collect_valid_rows(
            rows, inspections, pattern_by_code, pattern_by_alias, state, issues
        )
        self._apply_duplicate_hash_issues(state, issues)
        self._append_unmapped_issues(scan, state.mapped_paths, issues)
        return self._persist_validation_batch(
            session, actor, request, scan, state.valid_items, issues, source_snapshot
        )

    def _read_mapping_data(
        self, session: Session, request: ImportValidateRequest
    ) -> bytes | None:
        if request.mapping_asset_id is None:
            return None
        from app.models import Asset

        asset = session.get(Asset, str(request.mapping_asset_id))
        if (
            asset is None
            or asset.kind != "sample_mapping"
            or asset.status != "active"
            or asset.sha256 != request.expected_mapping_sha256
        ):
            raise bad_request("IMPORT_MAPPING_INVALID", "映射资产不存在或SHA-256不匹配")
        if asset.detected_format.casefold() != request.mapping_format:
            raise bad_request("IMPORT_MAPPING_INVALID", "映射格式与上传资产不一致")
        mapping_data = self.storage.read_bytes(
            asset.storage_key, self.settings.max_upload_bytes
        )
        if hashlib.sha256(mapping_data).hexdigest() != request.expected_mapping_sha256:
            raise bad_request("IMPORT_MAPPING_INVALID", "映射资产内容已变化")
        return mapping_data

    def _parse_mapping_rows(
        self, mapping_data: bytes | None, request: ImportValidateRequest
    ) -> tuple[list[MappingRow], list[IssueData]]:
        rows: list[MappingRow] = []
        issues: list[IssueData] = []
        if mapping_data is not None and request.mapping_format is not None:
            try:
                rows = self.parser.parse(mapping_data, request.mapping_format)
            except AppError:
                rows = []
                issues.append(
                    IssueData(
                        "error",
                        "IMPORT_MAPPING_INVALID",
                        "映射文件无法按声明格式解析",
                        row_number=1,
                    )
                )
        return rows, issues

    @staticmethod
    def _source_scan_issues(scan: Any) -> list[IssueData]:
        return [
            IssueData(
                "error",
                source_issue.code,
                source_issue.message,
                relative_path=source_issue.relative_path,
            )
            for source_issue in scan.issues
        ]

    def _inspect_source_files(
        self, request: ImportValidateRequest, scan: Any, issues: list[IssueData]
    ) -> tuple[dict[str, StoredImage | None], dict[str, dict[str, Any]]]:
        inspections: dict[str, StoredImage | None] = {}
        source_snapshot: dict[str, dict[str, Any]] = {}
        for source in scan.entries:
            try:
                data = self.storage.read_source(request.source_root_key, source.relative_path)
                inspection = self.storage.inspect_image(data)
                inspections[source.relative_path] = inspection
                source_snapshot[source.relative_path] = {
                    "sha256": inspection.sha256,
                    "byte_size": inspection.byte_size,
                }
            except AppError as exc:
                inspections[source.relative_path] = None
                issues.append(
                    IssueData(
                        "error",
                        exc.code,
                        "源文件未通过大小、真实格式或解码校验",
                        relative_path=source.relative_path,
                    )
                )
        return inspections, source_snapshot

    @staticmethod
    def _pattern_index(
        session: Session,
    ) -> tuple[dict[str, Pattern], dict[str, PatternAlias]]:
        patterns = session.scalars(
            select(Pattern).where(Pattern.deleted_at.is_(None), Pattern.status == "active")
        ).all()
        aliases = session.scalars(
            select(PatternAlias).where(PatternAlias.deleted_at.is_(None))
        ).all()
        pattern_by_code = {pattern.code.upper(): pattern for pattern in patterns}
        pattern_by_alias = {alias.alias_norm: alias for alias in aliases}
        return pattern_by_code, pattern_by_alias

    def _collect_valid_rows(
        self,
        rows: list[MappingRow],
        inspections: dict[str, StoredImage | None],
        pattern_by_code: dict[str, Pattern],
        pattern_by_alias: dict[str, PatternAlias],
        state: _RowValidationState,
        issues: list[IssueData],
    ) -> None:
        for row in rows:
            item = self._validate_single_row(
                row, inspections, pattern_by_code, pattern_by_alias, state, issues
            )
            if item is not None:
                state.valid_items.append(item)

    def _validate_single_row(
        self,
        row: MappingRow,
        inspections: dict[str, StoredImage | None],
        pattern_by_code: dict[str, Pattern],
        pattern_by_alias: dict[str, PatternAlias],
        state: _RowValidationState,
        issues: list[IssueData],
    ) -> dict[str, Any] | None:
        if row.error or row.entry is None:
            issues.append(
                IssueData(
                    "error",
                    "IMPORT_MAPPING_INVALID",
                    row.error or "映射行无效",
                    row_number=row.row_number,
                    relative_path=row.relative_path,
                )
            )
            return None
        entry = row.entry
        row_issue_start = len(issues)
        relative_path = self._normalize_row_path(row, entry, issues)
        if relative_path is None:
            return None
        if not self._claim_mapping_path(relative_path, row, state, issues):
            return None
        inspection = inspections.get(relative_path)
        if inspection is None:
            issues.append(
                IssueData(
                    "error",
                    "SOURCE_IMAGE_UNAVAILABLE",
                    "映射引用的源图像不存在或未通过解码校验",
                    row_number=row.row_number,
                    relative_path=relative_path,
                )
            )
            return None
        if inspection.sha256 != entry.sha256:
            issues.append(
                IssueData(
                    "error",
                    "SOURCE_SHA256_MISMATCH",
                    "源图像SHA-256与映射不一致",
                    row_number=row.row_number,
                    relative_path=relative_path,
                    field="sha256",
                )
            )
            return None
        resolved = self._resolve_labels(
            entry, pattern_by_code, pattern_by_alias, row, relative_path, issues
        )
        if resolved is None:
            return None
        primary, labels = resolved
        metadata = self._validate_row_metadata(row, entry, relative_path, issues)
        if metadata is None:
            return None
        self._note_isolation_fields(row, entry, relative_path, issues)
        self._record_split_assignments(row, entry, relative_path, state, issues)
        state.hash_paths.setdefault(inspection.sha256, []).append(relative_path)
        if any(issue.severity == "error" for issue in issues[row_issue_start:]):
            return None
        return {
            "row_number": row.row_number,
            "relative_path": relative_path,
            "sha256": inspection.sha256,
            "physical_tile_id": entry.physical_tile_id,
            "capture_batch_id": entry.capture_batch_id,
            "variant": entry.variant,
            "split": entry.split,
            "source": entry.source,
            "data_origin": metadata["data_origin"],
            "primary_pattern_id": primary.id,
            "labels": [label.model_dump(mode="json") for label in labels],
            "metadata": metadata,
        }

    def _normalize_row_path(
        self, row: MappingRow, entry: MappingEntry, issues: list[IssueData]
    ) -> str | None:
        try:
            return self.storage.normalize_relative_path(entry.relative_path)
        except AppError:
            issues.append(
                IssueData(
                    "error",
                    "IMPORT_PATH_INVALID",
                    "映射相对路径无效",
                    row_number=row.row_number,
                    relative_path=entry.relative_path[:1024],
                    field="relative_path",
                )
            )
            return None

    def _claim_mapping_path(
        self,
        relative_path: str,
        row: MappingRow,
        state: _RowValidationState,
        issues: list[IssueData],
    ) -> bool:
        if relative_path in state.mapped_paths:
            issues.append(
                IssueData(
                    "error",
                    "DUPLICATE_MAPPING_PATH",
                    "映射相对路径重复",
                    row_number=row.row_number,
                    relative_path=relative_path,
                    field="relative_path",
                )
            )
            return False
        state.mapped_paths.add(relative_path)
        state.row_paths[relative_path] = row.row_number
        return True

    def _validate_row_metadata(
        self,
        row: MappingRow,
        entry: MappingEntry,
        relative_path: str,
        issues: list[IssueData],
    ) -> dict[str, Any] | None:
        if set(entry.metadata) - _METADATA_KEYS:
            issues.append(
                IssueData(
                    "error",
                    "IMPORT_METADATA_INVALID",
                    "metadata仅允许data_origin和note",
                    row_number=row.row_number,
                    relative_path=relative_path,
                    field="metadata",
                )
            )
            return None
        data_origin = entry.metadata.get("data_origin", _DEFAULT_DATA_ORIGIN)
        if data_origin not in _DATA_ORIGINS:
            issues.append(
                IssueData(
                    "error",
                    "IMPORT_METADATA_INVALID",
                    "metadata.data_origin无效",
                    row_number=row.row_number,
                    relative_path=relative_path,
                    field="metadata.data_origin",
                )
            )
            return None
        metadata: dict[str, Any] = {"data_origin": data_origin}
        if "note" in entry.metadata:
            note = entry.metadata["note"]
            if not isinstance(note, str) or len(note) > _MAX_NOTE_LENGTH:
                issues.append(
                    IssueData(
                        "error",
                        "IMPORT_METADATA_INVALID",
                        "metadata.note必须为不超过512字符的字符串",
                        row_number=row.row_number,
                        relative_path=relative_path,
                        field="metadata.note",
                    )
                )
                return None
            metadata["note"] = note
        return metadata

    def _note_isolation_fields(
        self,
        row: MappingRow,
        entry: MappingEntry,
        relative_path: str,
        issues: list[IssueData],
    ) -> None:
        if not entry.physical_tile_id or not entry.capture_batch_id:
            issues.append(
                IssueData(
                    "warning",
                    "ISOLATION_FIELDS_REQUIRED",
                    "缺少实物或拍摄批次，样本不会自动获得训练资格",
                    row_number=row.row_number,
                    relative_path=relative_path,
                )
            )

    def _record_split_assignments(
        self,
        row: MappingRow,
        entry: MappingEntry,
        relative_path: str,
        state: _RowValidationState,
        issues: list[IssueData],
    ) -> None:
        if entry.split and entry.physical_tile_id:
            previous = state.physical_splits.setdefault(entry.physical_tile_id, entry.split)
            if previous != entry.split:
                issues.append(
                    IssueData(
                        "error",
                        "SPLIT_ISOLATION_CONFLICT",
                        "同一实物被分配到不同split",
                        row_number=row.row_number,
                        relative_path=relative_path,
                        field="split",
                    )
                )
        if entry.split and entry.capture_batch_id:
            previous = state.capture_splits.setdefault(entry.capture_batch_id, entry.split)
            if previous != entry.split:
                issues.append(
                    IssueData(
                        "error",
                        "SPLIT_ISOLATION_CONFLICT",
                        "同一拍摄批次被分配到不同split",
                        row_number=row.row_number,
                        relative_path=relative_path,
                        field="split",
                    )
                )

    def _apply_duplicate_hash_issues(
        self, state: _RowValidationState, issues: list[IssueData]
    ) -> None:
        for _digest, paths in state.hash_paths.items():
            if len(paths) > 1:
                for path in paths:
                    issues.append(
                        IssueData(
                            "error",
                            "DUPLICATE_SHA256",
                            "不同映射路径引用了相同图像内容",
                            row_number=state.row_paths.get(path),
                            relative_path=path,
                            field="sha256",
                        )
                    )
                    state.valid_items[:] = [
                        item for item in state.valid_items if item["relative_path"] != path
                    ]

    @staticmethod
    def _append_unmapped_issues(
        scan: Any, mapped_paths: set[str], issues: list[IssueData]
    ) -> None:
        for source in scan.entries:
            if source.relative_path not in mapped_paths:
                issues.append(
                    IssueData(
                        "warning",
                        "UNMAPPED_IMAGE",
                        "图像没有明确标签映射，只能盘点，不能据此训练",
                        relative_path=source.relative_path,
                    )
                )

    def _persist_validation_batch(
        self,
        session: Session,
        actor: User,
        request: ImportValidateRequest,
        scan: Any,
        valid_items: list[dict[str, Any]],
        issues: list[IssueData],
        source_snapshot: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        validation_hash = sha256_json(
            {
                "schema_version": "sample-import-validation.v1",
                "source_root_key": request.source_root_key,
                "mapping_sha256": request.expected_mapping_sha256,
                "mapping_format": request.mapping_format,
                "source_files": source_snapshot,
            }
        )
        session.commit()
        with session.begin():
            batch = SampleImportBatch(
                requested_by=actor.id,
                source_root_key=request.source_root_key,
                mapping_asset_id=str(request.mapping_asset_id) if request.mapping_asset_id else None,
                mapping_format=request.mapping_format,
                mapping_sha256=request.expected_mapping_sha256,
                validation_request_hash=validation_hash,
                total_count=len(scan.entries),
                valid_count=len(valid_items),
                error_count=sum(issue.severity == "error" for issue in issues),
                warning_count=sum(issue.severity == "warning" for issue in issues),
                validation_expires_at=utc_now()
                + timedelta(seconds=self.settings.import_validation_ttl_seconds),
                validated_items_json=valid_items,
                source_snapshot_json={"files": source_snapshot},
            )
            session.add(batch)
            session.flush()
            self._add_batch_issues(session, batch, issues)
            self.audit.record(
                session,
                actor,
                "sample_imports.validate",
                "sample_import_batch",
                batch.id,
                details={
                    "source_root_key": batch.source_root_key,
                    "total_count": batch.total_count,
                    "valid_count": batch.valid_count,
                    "error_count": batch.error_count,
                    "warning_count": batch.warning_count,
                },
            )
            return batch_dict(batch)

    @staticmethod
    def _add_batch_issues(
        session: Session, batch: SampleImportBatch, issues: list[IssueData]
    ) -> None:
        for issue in issues:
            session.add(
                SampleImportIssue(
                    batch_id=batch.id,
                    row_number=issue.row_number,
                    relative_path=issue.relative_path or ".",
                    severity=issue.severity,
                    code=issue.code,
                    message=issue.message[:512],
                    field=issue.field,
                    context_json={},
                )
            )

    def get(self, session: Session, batch_id: str) -> dict[str, Any]:
        return batch_dict(self._get(session, batch_id))

    def issues(self, session: Session, batch_id: str, page: int, page_size: int, severity: str | None) -> dict[str, Any]:
        batch = self._get(session, batch_id)
        statement = select(SampleImportIssue).where(SampleImportIssue.batch_id == batch.id)
        if severity:
            statement = statement.where(SampleImportIssue.severity == severity)
        result = paginate(
            session, statement.order_by(SampleImportIssue.created_at, SampleImportIssue.id), page, page_size
        )
        return {
            **result.as_dict(),
            "items": [
                {
                    "id": issue.id,
                    "batch_id": issue.batch_id,
                    "row_number": issue.row_number,
                    "relative_path": issue.relative_path,
                    "severity": issue.severity,
                    "code": issue.code,
                    "message": issue.message,
                    "field": issue.field,
                    "context": issue.context_json,
                    "resolution_status": issue.resolution_status,
                    "created_at": isoformat(issue.created_at),
                }
                for issue in result.items
            ],
        }

    def commit(
        self,
        session: Session,
        actor: User,
        batch_id: str,
        validation_request_hash: str,
        expected_lock_version: int,
        idempotency_key: str,
    ) -> OperationResult:
        batch = self._get(session, batch_id)
        self._check_commit(batch, validation_request_hash, expected_lock_version)
        items = list(batch.validated_items_json)
        source_root_key = batch.source_root_key
        snapshot = dict(batch.source_snapshot_json)
        session.commit()
        self._assert_fresh(source_root_key, snapshot)
        prepared: list[tuple[dict[str, Any], StoredImage]] = []
        try:
            for item in items:
                data = self.storage.read_source(source_root_key, item["relative_path"])
                stored = self.storage.store_image(io.BytesIO(data), item["relative_path"])
                if stored.sha256 != item["sha256"]:
                    raise conflict("IMPORT_VALIDATION_STALE", "源图像在校验后发生变化")
                prepared.append((item, stored))
            self._assert_fresh(source_root_key, snapshot)
            payload = {
                "batch_id": batch_id,
                "validation_request_hash": validation_request_hash,
                "expected_lock_version": expected_lock_version,
            }

            def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
                current = self._get(session, batch_id)
                self._check_commit(current, validation_request_hash, expected_lock_version)
                current.status = "committing"
                session.flush()
                sample_ids: list[str] = []
                for item, stored in prepared:
                    asset = self.assets.create_image(session, actor, stored)
                    sample = Sample(
                        asset_id=asset.id,
                        import_batch_id=current.id,
                        physical_tile_id=item["physical_tile_id"],
                        capture_batch_id=item["capture_batch_id"],
                        variant=item["variant"],
                        split=item["split"],
                        source=item["source"],
                        data_origin=item["data_origin"],
                        relative_path=item["relative_path"],
                        sha256=item["sha256"],
                        label_status="pending",
                        governance_json={"metadata": item["metadata"]},
                    )
                    session.add(sample)
                    session.flush()
                    labels = [SampleLabelInput.model_validate(label) for label in item["labels"]]
                    self.samples._apply_labels(session, actor, sample, labels, current.mapping_format or "unknown")
                    sample_ids.append(sample.id)
                current.status = "committed"
                current.committed_request_hash = validation_request_hash
                current.completed_at = utc_now()
                current.lock_version += 1
                self.audit.record(
                    session,
                    actor,
                    "sample_imports.commit",
                    "sample_import_batch",
                    current.id,
                    details={"sample_count": len(sample_ids)},
                )
                return {**batch_dict(current), "sample_ids": sample_ids}, 200, "sample_import_batch", current.id

            result = self.idempotency.execute(
                session, actor, "sample_import_commit", idempotency_key, payload, handler
            )
            if result.replay:
                for _, stored in prepared:
                    self.storage.delete(stored.storage_key)
            return result
        except Exception:
            for _, stored in prepared:
                self.storage.delete(stored.storage_key)
            raise

    def cancel(
        self,
        session: Session,
        actor: User,
        batch_id: str,
        expected_lock_version: int | None,
        idempotency_key: str,
    ) -> OperationResult:
        payload = {"batch_id": batch_id, "expected_lock_version": expected_lock_version}

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            batch = self._get(session, batch_id)
            if expected_lock_version is not None and batch.lock_version != expected_lock_version:
                raise conflict("LOCK_VERSION_CONFLICT", "导入批次锁版本已变化")
            if batch.status != "validated":
                raise conflict("TASK_STATE_CONFLICT", "只有未提交批次可以取消")
            batch.status = "cancelled"
            batch.completed_at = utc_now()
            batch.lock_version += 1
            self.audit.record(session, actor, "sample_imports.cancel", "sample_import_batch", batch.id)
            return batch_dict(batch), 200, "sample_import_batch", batch.id

        return self.idempotency.execute(session, actor, "sample_import_cancel", idempotency_key, payload, handler)

    def _resolve_labels(
        self,
        entry: Any,
        pattern_by_code: dict[str, Pattern],
        pattern_by_alias: dict[str, PatternAlias],
        row: MappingRow,
        relative_path: str,
        issues: list[IssueData],
    ) -> tuple[Pattern, list[SampleLabelInput]] | None:
        def invalid(code: str, message: str) -> None:
            issues.append(IssueData("error", code, message, row.row_number, relative_path))

        primary: Pattern | None = None
        if entry.pattern_code:
            primary = pattern_by_code.get(entry.pattern_code.upper())
            if primary is None:
                invalid("PATTERN_CODE_INVALID", "主标签pattern_code无法唯一解析")
        if entry.pattern_name and primary and entry.pattern_name != primary.name:
            invalid("PATTERN_NAME_MISMATCH", "pattern_name与pattern_code不一致")
        for alias_text in entry.aliases:
            alias = pattern_by_alias.get(alias_text.casefold())
            if alias is None or (primary and alias.pattern_id != primary.id):
                invalid("ALIAS_AMBIGUOUS", "别名无法解析或指向不同图案")
            elif primary is None:
                primary = next(
                    (pattern for pattern in pattern_by_code.values() if pattern.id == alias.pattern_id),
                    None,
                )
        labels: list[SampleLabelInput] = []
        for mapping_label in entry.labels:
            pattern = pattern_by_code.get(mapping_label.pattern_code.upper())
            if pattern is None:
                invalid("PATTERN_CODE_INVALID", "多标签pattern_code无法唯一解析")
                continue
            if mapping_label.label_role == "primary":
                if primary and primary.id != pattern.id:
                    invalid("PRIMARY_LABEL_CONFLICT", "主标签字段之间存在冲突")
                primary = pattern
            labels.append(
                SampleLabelInput(
                    pattern_id=pattern.id,
                    label_role=mapping_label.label_role,
                    confirmation_status=mapping_label.confirmation_status,
                )
            )
        if primary is None:
            invalid("MISSING_PRIMARY_LABEL", "缺少可唯一解析的主标签")
            return None
        if not any(label.label_role == "primary" for label in labels):
            labels.append(
                SampleLabelInput(pattern_id=primary.id, label_role="primary", confirmation_status="pending")
            )
        if sum(label.label_role == "primary" for label in labels) != 1:
            invalid("PRIMARY_LABEL_CONFLICT", "每个样本只能有一个主标签")
            return None
        if any(issue.severity == "error" and issue.row_number == row.row_number and issue.relative_path == relative_path for issue in issues):
            return None
        return primary, labels

    def _assert_fresh(self, source_root_key: str, snapshot: dict[str, Any]) -> None:
        expected = snapshot.get("files", {})
        scan = self.storage.scan_source(source_root_key)
        if scan.issues or {entry.relative_path for entry in scan.entries} != set(expected):
            raise conflict("IMPORT_VALIDATION_STALE", "导入目录在校验后发生变化，请重新校验")
        for entry in scan.entries:
            data = self.storage.read_source(source_root_key, entry.relative_path)
            digest = hashlib.sha256(data).hexdigest()
            if expected[entry.relative_path] != {"sha256": digest, "byte_size": len(data)}:
                raise conflict("IMPORT_VALIDATION_STALE", "导入目录在校验后发生变化，请重新校验")

    @staticmethod
    def _check_commit(batch: SampleImportBatch, digest: str, lock_version: int) -> None:
        if batch.validation_request_hash != digest:
            raise conflict("IMPORT_VALIDATION_STALE", "提交哈希与校验批次不匹配")
        if batch.lock_version != lock_version:
            raise conflict("LOCK_VERSION_CONFLICT", "导入批次锁版本已变化")
        if batch.status != "validated":
            raise conflict("TASK_STATE_CONFLICT", "导入批次当前状态不能提交")
        if ensure_utc(batch.validation_expires_at) <= utc_now():
            raise conflict("IMPORT_VALIDATION_STALE", "导入校验已过期，请重新校验")
        if batch.error_count > 0 or batch.valid_count == 0 or not batch.validated_items_json:
            raise bad_request("IMPORT_MAPPING_INVALID", "存在导入错误或没有明确映射的有效样本，不能提交")

    @staticmethod
    def _get(session: Session, batch_id: str) -> SampleImportBatch:
        batch = session.get(SampleImportBatch, batch_id)
        if batch is None:
            raise not_found("样本导入批次")
        return batch


def batch_dict(batch: SampleImportBatch) -> dict[str, Any]:
    return {
        "id": batch.id,
        "source_root_key": batch.source_root_key,
        "mapping_asset_id": batch.mapping_asset_id,
        "mapping_format": batch.mapping_format,
        "mapping_sha256": batch.mapping_sha256,
        "status": batch.status,
        "validation_request_hash": batch.validation_request_hash,
        "committed_request_hash": batch.committed_request_hash,
        "total_count": batch.total_count,
        "valid_count": batch.valid_count,
        "error_count": batch.error_count,
        "warning_count": batch.warning_count,
        "validation_expires_at": isoformat(batch.validation_expires_at),
        "started_at": isoformat(batch.started_at),
        "completed_at": isoformat(batch.completed_at),
        "error_code": batch.error_code,
        "error_message": batch.error_message,
        "lock_version": batch.lock_version,
        "created_at": isoformat(batch.created_at),
        "updated_at": isoformat(batch.updated_at),
    }