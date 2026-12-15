from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.security import utc_now
from app.models.base import Base, CreatedAtMixin, TimestampMixin, new_uuid


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('admin','reviewer','user')", name="role"),
        CheckConstraint("status IN ('active','disabled')", name="status"),
        CheckConstraint("must_change_password IN (0,1)", name="must_change_password"),
        Index("ix_users_role_status", "role", "status"),
        Index("ix_users_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    username: Mapped[str] = mapped_column(String(64))
    username_norm: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(128))
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[str] = mapped_column(String(16), default="user")
    status: Mapped[str] = mapped_column(String(16), default="active")
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=True)
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SessionRecord(CreatedAtMixin, Base):
    __tablename__ = "sessions"
    __table_args__ = (
        Index("ix_sessions_user_revoked_expires", "user_id", "revoked_at", "expires_at"),
        Index("ix_sessions_expires_at", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoke_reason: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(256))
    ip_summary: Mapped[str | None] = mapped_column(String(64))


class Pattern(TimestampMixin, Base):
    __tablename__ = "patterns"
    __table_args__ = (
        CheckConstraint("status IN ('active','inactive')", name="status"),
        Index("ix_patterns_name", "name"),
        Index("ix_patterns_status_deleted", "status", "deleted_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    parent_pattern_id: Mapped[str | None] = mapped_column(
        ForeignKey("patterns.id", ondelete="RESTRICT")
    )
    color_variant: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="active")
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PatternAlias(CreatedAtMixin, Base):
    __tablename__ = "pattern_aliases"
    __table_args__ = (
        Index("ix_pattern_aliases_pattern_deleted", "pattern_id", "deleted_at"),
        Index("ix_pattern_aliases_norm_deleted", "alias_norm", "deleted_at"),
        Index(
            "uq_pattern_aliases_active_norm",
            "alias_norm",
            unique=True,
            sqlite_where=text("deleted_at IS NULL"),
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    pattern_id: Mapped[str] = mapped_column(ForeignKey("patterns.id", ondelete="RESTRICT"))
    alias: Mapped[str] = mapped_column(String(128))
    alias_norm: Mapped[str] = mapped_column(String(128))
    source: Mapped[str | None] = mapped_column(String(64))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Asset(CreatedAtMixin, Base):
    __tablename__ = "assets"
    __table_args__ = (
        CheckConstraint("byte_size > 0", name="byte_size"),
        CheckConstraint("width IS NULL OR width > 0", name="width"),
        CheckConstraint("height IS NULL OR height > 0", name="height"),
        CheckConstraint(
            "kind IN ('original','derived','preview','export','model_report','sample_mapping','model_package')",
            name="kind",
        ),
        CheckConstraint("status IN ('active','quarantined','deleted')", name="status"),
        CheckConstraint("has_alpha IN (0,1)", name="has_alpha"),
        Index("ix_assets_sha256_size", "sha256", "byte_size"),
        Index("ix_assets_uploader_created", "uploader_user_id", "created_at"),
        Index("ix_assets_kind_status", "kind", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    uploader_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    storage_key: Mapped[str] = mapped_column(String(256), unique=True)
    original_filename: Mapped[str | None] = mapped_column(String(256))
    media_type: Mapped[str] = mapped_column(String(128))
    detected_format: Mapped[str] = mapped_column(String(32))
    byte_size: Mapped[int] = mapped_column(BigInteger)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    channels: Mapped[int | None] = mapped_column(Integer)
    color_mode: Mapped[str | None] = mapped_column(String(32))
    has_alpha: Mapped[bool] = mapped_column(Boolean, default=False)
    sha256: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(16), default="active")
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConfigVersion(TimestampMixin, Base):
    __tablename__ = "config_versions"
    __table_args__ = (
        UniqueConstraint("name", "version", name="uq_config_versions_name_version"),
        CheckConstraint("status IN ('draft','validated','published','retired')", name="status"),
        Index("ix_config_versions_status_created", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(128))
    version: Mapped[str] = mapped_column(String(64))
    schema_version: Mapped[str] = mapped_column(String(32), default="algorithm-config.v1")
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    sha256: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(16), default="draft")
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    published_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validation_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ModelVersion(TimestampMixin, Base):
    __tablename__ = "model_versions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('draft','building','validated','published','failed','retired')",
            name="status",
        ),
        CheckConstraint("data_origin IN ('synthetic','real','mixed')", name="data_origin"),
        CheckConstraint("is_synthetic IN (0,1)", name="is_synthetic"),
        CheckConstraint("is_current IN (0,1)", name="is_current"),
        CheckConstraint(
            "(data_origin = 'synthetic' AND is_synthetic = 1) OR (data_origin != 'synthetic' AND is_synthetic = 0)",
            name="synthetic_origin",
        ),
        Index("ix_model_versions_status_current", "status", "is_current"),
        Index("ix_model_versions_created_at", "created_at"),
        Index("ix_model_versions_artifact_hash", "artifact_manifest_hash"),
        Index(
            "uq_model_versions_current",
            "is_current",
            unique=True,
            sqlite_where=text("is_current = 1"),
            postgresql_where=text("is_current = 1"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    version: Mapped[str] = mapped_column(String(64), unique=True)
    parent_model_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(16), default="draft")
    algorithm_name: Mapped[str] = mapped_column(String(128))
    algorithm_version: Mapped[str] = mapped_column(String(64))
    schema_version: Mapped[str] = mapped_column(String(32), default="tile-model/v1")
    config_version_id: Mapped[str] = mapped_column(ForeignKey("config_versions.id", ondelete="RESTRICT"))
    dataset_manifest_hash: Mapped[str | None] = mapped_column(String(64))
    artifact_manifest_hash: Mapped[str | None] = mapped_column(String(64))
    dataset_manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    dependency_manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    thresholds_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    seed_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    artifact_manifest_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    model_storage_key: Mapped[str | None] = mapped_column(String(256))
    evaluation_report_asset_id: Mapped[str | None] = mapped_column(
        ForeignKey("assets.id", ondelete="RESTRICT")
    )
    data_origin: Mapped[str] = mapped_column(String(16))
    is_synthetic: Mapped[bool] = mapped_column(Boolean)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    published_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    validation_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class RecognitionTask(TimestampMixin, Base):
    __tablename__ = "recognition_tasks"
    __table_args__ = (
        UniqueConstraint("owner_user_id", "idempotency_key", name="uq_recognition_tasks_owner_key"),
        CheckConstraint(
            "status IN ('UPLOADED','RECOGNIZING','REVIEW_QUEUED','REVIEWING','RECOGNIZING_REVISION','COMPLETED','FAILED','CANCELLED','ARCHIVED')",
            name="status",
        ),
        CheckConstraint("lock_version >= 0", name="lock_version"),
        CheckConstraint(
            "final_outcome IS NULL OR (final_outcome = 'confirmed' AND final_pattern_id IS NOT NULL AND confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL) OR (final_outcome = 'unable_to_determine' AND final_pattern_id IS NULL)",
            name="final_outcome",
        ),
        Index("ix_recognition_tasks_owner_content", "owner_user_id", "content_sha256"),
        Index("ix_recognition_tasks_queue", "status", "assignee_user_id", "priority", "created_at"),
        Index("ix_recognition_tasks_owner_created", "owner_user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    assignee_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    original_asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    current_asset_version_id: Mapped[str | None] = mapped_column(String(36))
    current_attempt_id: Mapped[str | None] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(32), default="UPLOADED")
    clean_mode: Mapped[str | None] = mapped_column(String(16))
    clean_status: Mapped[str | None] = mapped_column(String(16))
    current_cleaning_job_id: Mapped[str | None] = mapped_column(String(36))
    priority: Mapped[int] = mapped_column(Integer, default=0)
    final_pattern_id: Mapped[str | None] = mapped_column(ForeignKey("patterns.id", ondelete="RESTRICT"))
    final_outcome: Mapped[str | None] = mapped_column(String(32))
    confirmed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    content_sha256: Mapped[str] = mapped_column(String(64))
    intake_description: Mapped[str | None] = mapped_column(Text)
    dedup_of_task_id: Mapped[str | None] = mapped_column(
        ForeignKey("recognition_tasks.id", ondelete="RESTRICT")
    )
    lock_version: Mapped[int] = mapped_column(Integer, default=0)
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(36))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CleaningJob(CreatedAtMixin, Base):
    __tablename__ = "cleaning_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','running','succeeded','failed','needs_review','skipped')",
            name="status",
        ),
        Index("ix_cleaning_jobs_task_created", "task_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    task_id: Mapped[str] = mapped_column(ForeignKey("recognition_tasks.id", ondelete="RESTRICT"))
    profile: Mapped[str] = mapped_column(String(16), default="single")
    mode: Mapped[str] = mapped_column(String(16), default="auto")
    status: Mapped[str] = mapped_column(String(16), default="pending")
    method: Mapped[str | None] = mapped_column(String(32))
    input_asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    output_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    quad_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    qc_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    locate_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    trace_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(64))
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AssetVersion(CreatedAtMixin, Base):
    __tablename__ = "asset_versions"
    __table_args__ = (
        UniqueConstraint("task_id", "version_no", name="uq_asset_versions_task_version"),
        Index("ix_asset_versions_task_parent", "task_id", "parent_version_id"),
        Index("ix_asset_versions_derived_asset", "derived_asset_id"),
        Index("ix_asset_versions_content_sha256", "content_sha256"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    task_id: Mapped[str] = mapped_column(ForeignKey("recognition_tasks.id", ondelete="RESTRICT"))
    parent_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("asset_versions.id", ondelete="RESTRICT")
    )
    version_no: Mapped[int] = mapped_column(Integer)
    root_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("asset_versions.id", ondelete="RESTRICT")
    )
    base_asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    derived_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    preview_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    operation_chain_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    schema_version: Mapped[str] = mapped_column(String(32), default="review.v1")
    content_sha256: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    creation_reason: Mapped[str] = mapped_column(String(32))


class RecognitionAttempt(TimestampMixin, Base):
    __tablename__ = "recognition_attempts"
    __table_args__ = (
        UniqueConstraint("task_id", "sequence_no", name="uq_recognition_attempts_task_sequence"),
        CheckConstraint(
            "trigger_type IN ('initial','explicit_reidentify','retry')", name="trigger_type"
        ),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled','superseded')",
            name="status",
        ),
        Index("ix_recognition_attempts_task_created", "task_id", "created_at"),
        Index("ix_recognition_attempts_model", "model_version_id"),
        Index("ix_recognition_attempts_status_lease", "status", "lease_expires_at"),
        Index(
            "uq_recognition_attempts_active_task",
            "task_id",
            unique=True,
            sqlite_where=text("status IN ('queued','running')"),
            postgresql_where=text("status IN ('queued','running')"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    task_id: Mapped[str] = mapped_column(ForeignKey("recognition_tasks.id", ondelete="RESTRICT"))
    parent_attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("recognition_attempts.id", ondelete="RESTRICT")
    )
    sequence_no: Mapped[int] = mapped_column(Integer)
    trigger_type: Mapped[str] = mapped_column(String(32))
    input_asset_version_id: Mapped[str] = mapped_column(
        ForeignKey("asset_versions.id", ondelete="RESTRICT")
    )
    model_version_id: Mapped[str] = mapped_column(ForeignKey("model_versions.id", ondelete="RESTRICT"))
    config_version_id: Mapped[str] = mapped_column(ForeignKey("config_versions.id", ondelete="RESTRICT"))
    input_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    running_owner: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requested_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    quality_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    diagnostics_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(36))


class Candidate(CreatedAtMixin, Base):
    __tablename__ = "candidates"
    __table_args__ = (
        UniqueConstraint("attempt_id", "rank", name="uq_candidates_attempt_rank"),
        UniqueConstraint("attempt_id", "pattern_id", name="uq_candidates_attempt_pattern"),
        CheckConstraint("rank >= 1", name="rank"),
        CheckConstraint("gate_passed IN (0,1)", name="gate_passed"),
        Index("ix_candidates_pattern", "pattern_id"),
        Index("ix_candidates_attempt_gate_rank", "attempt_id", "gate_passed", "rank"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    attempt_id: Mapped[str] = mapped_column(ForeignKey("recognition_attempts.id", ondelete="RESTRICT"))
    pattern_id: Mapped[str] = mapped_column(ForeignKey("patterns.id", ondelete="RESTRICT"))
    rank: Mapped[int] = mapped_column(Integer)
    distance: Mapped[float | None] = mapped_column(Float)
    distance_squared: Mapped[float | None] = mapped_column(Float)
    margin: Mapped[float | None] = mapped_column(Float)
    similarity_score: Mapped[float | None] = mapped_column(Float)
    gate_passed: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class IntakeDraft(TimestampMixin, Base):
    __tablename__ = "intake_drafts"
    __table_args__ = (
        UniqueConstraint("task_id", name="uq_intake_drafts_task"),
        CheckConstraint(
            "status IN ('pending','approved','rejected','superseded')", name="status"
        ),
        Index("ix_intake_drafts_status_created", "status", "created_at"),
        Index("ix_intake_drafts_created", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    task_id: Mapped[str] = mapped_column(
        ForeignKey("recognition_tasks.id", ondelete="RESTRICT")
    )
    attempt_id: Mapped[str] = mapped_column(
        ForeignKey("recognition_attempts.id", ondelete="RESTRICT")
    )
    source_asset_id: Mapped[str | None] = mapped_column(
        ForeignKey("assets.id", ondelete="RESTRICT")
    )
    intake_description: Mapped[str | None] = mapped_column(Text)
    proposed_code: Mapped[str | None] = mapped_column(String(64))
    proposed_name: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    reviewer_approved_by: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    reviewer_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    admin_approved_by: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT")
    )
    admin_approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resulting_pattern_id: Mapped[str | None] = mapped_column(
        ForeignKey("patterns.id", ondelete="RESTRICT")
    )
    decision_note: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PRPoolItem(CreatedAtMixin, Base):
    __tablename__ = "pr_pool_items"
    __table_args__ = (
        CheckConstraint("status IN ('pending','accepted','rejected')", name="status"),
        Index("ix_pr_pool_items_status_created", "status", "created_at"),
        Index("ix_pr_pool_items_task", "task_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    task_id: Mapped[str] = mapped_column(ForeignKey("recognition_tasks.id", ondelete="RESTRICT"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    candidate_pattern_id: Mapped[str | None] = mapped_column(
        ForeignKey("patterns.id", ondelete="RESTRICT")
    )
    match_level: Mapped[str | None] = mapped_column(String(32))
    user_label: Mapped[str] = mapped_column(String(32))
    note: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending")
    reviewed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewAction(CreatedAtMixin, Base):
    __tablename__ = "review_actions"
    __table_args__ = (
        Index("ix_review_actions_task_created", "task_id", "created_at"),
        Index("ix_review_actions_actor_created", "actor_user_id", "created_at"),
        Index("ix_review_actions_request_id", "request_id"),
        Index(
            "uq_review_actions_actor_action_key",
            "actor_user_id",
            "action_type",
            "idempotency_key",
            unique=True,
            sqlite_where=text("idempotency_key IS NOT NULL"),
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    task_id: Mapped[str] = mapped_column(ForeignKey("recognition_tasks.id", ondelete="RESTRICT"))
    attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("recognition_attempts.id", ondelete="RESTRICT")
    )
    asset_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("asset_versions.id", ondelete="RESTRICT")
    )
    actor_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    action_type: Mapped[str] = mapped_column(String(64))
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str | None] = mapped_column(String(32))
    from_lock_version: Mapped[int | None] = mapped_column(Integer)
    to_lock_version: Mapped[int | None] = mapped_column(Integer)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    undo_of_action_id: Mapped[str | None] = mapped_column(
        ForeignKey("review_actions.id", ondelete="RESTRICT")
    )
    request_id: Mapped[str | None] = mapped_column(String(36))
    idempotency_key: Mapped[str | None] = mapped_column(String(128))


class SampleImportBatch(TimestampMixin, Base):
    __tablename__ = "sample_import_batches"
    __table_args__ = (
        CheckConstraint(
            "status IN ('validated','committing','committed','failed','expired','cancelled')",
            name="status",
        ),
        CheckConstraint("lock_version >= 0", name="lock_version"),
        Index("ix_sample_import_batches_requester_created", "requested_by", "created_at"),
        Index("ix_sample_import_batches_status_expires", "status", "validation_expires_at"),
        Index("ix_sample_import_batches_validation_hash", "validation_request_hash"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    requested_by: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    source_root_key: Mapped[str] = mapped_column(String(128))
    mapping_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    mapping_format: Mapped[str | None] = mapped_column(String(16))
    mapping_sha256: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="validated")
    validation_request_hash: Mapped[str] = mapped_column(String(64))
    committed_request_hash: Mapped[str | None] = mapped_column(String(64))
    total_count: Mapped[int] = mapped_column(Integer, default=0)
    valid_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    warning_count: Mapped[int] = mapped_column(Integer, default=0)
    validation_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(String(256))
    lock_version: Mapped[int] = mapped_column(Integer, default=0)
    validated_items_json: Mapped[list[Any]] = mapped_column(JSON, default=list)
    source_snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class SampleImportIssue(CreatedAtMixin, Base):
    __tablename__ = "sample_import_issues"
    __table_args__ = (
        CheckConstraint("severity IN ('error','warning')", name="severity"),
        CheckConstraint(
            "resolution_status IN ('open','resolved')", name="resolution_status"
        ),
        CheckConstraint(
            "row_number IS NOT NULL OR relative_path IS NOT NULL", name="locator"
        ),
        Index("ix_sample_import_issues_batch_severity_code", "batch_id", "severity", "code"),
        Index("ix_sample_import_issues_batch_path", "batch_id", "relative_path"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    batch_id: Mapped[str] = mapped_column(ForeignKey("sample_import_batches.id", ondelete="RESTRICT"))
    row_number: Mapped[int | None] = mapped_column(Integer)
    relative_path: Mapped[str | None] = mapped_column(String(1024))
    severity: Mapped[str] = mapped_column(String(16))
    code: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(String(512))
    field: Mapped[str | None] = mapped_column(String(64))
    context_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    resolution_status: Mapped[str] = mapped_column(String(16), default="open")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Sample(TimestampMixin, Base):
    __tablename__ = "samples"
    __table_args__ = (
        UniqueConstraint("import_batch_id", "relative_path", name="uq_samples_batch_path"),
        CheckConstraint(
            "label_status IN ('unmapped','pending','confirmed','ambiguous','rejected','unable_to_determine')",
            name="label_status",
        ),
        CheckConstraint("split IS NULL OR split IN ('train','validation','test')", name="split"),
        CheckConstraint("training_eligible IN (0,1)", name="training_eligible"),
        CheckConstraint("data_origin IN ('synthetic','real','mixed')", name="data_origin"),
        Index("ix_samples_asset", "asset_id"),
        Index("ix_samples_physical_capture", "physical_tile_id", "capture_batch_id"),
        Index("ix_samples_split_eligible", "split", "training_eligible"),
        Index("ix_samples_label_status", "label_status"),
        Index("ix_samples_sha256", "sha256"),
        Index(
            "uq_samples_source_version",
            "source_task_id",
            "source_asset_version_id",
            unique=True,
            sqlite_where=text("source_task_id IS NOT NULL AND source_asset_version_id IS NOT NULL AND deleted_at IS NULL"),
            postgresql_where=text("source_task_id IS NOT NULL AND source_asset_version_id IS NOT NULL AND deleted_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    asset_id: Mapped[str] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    import_batch_id: Mapped[str | None] = mapped_column(
        ForeignKey("sample_import_batches.id", ondelete="RESTRICT")
    )
    source_task_id: Mapped[str | None] = mapped_column(
        ForeignKey("recognition_tasks.id", ondelete="RESTRICT")
    )
    source_attempt_id: Mapped[str | None] = mapped_column(
        ForeignKey("recognition_attempts.id", ondelete="RESTRICT")
    )
    source_asset_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("asset_versions.id", ondelete="RESTRICT")
    )
    physical_tile_id: Mapped[str | None] = mapped_column(String(128))
    capture_batch_id: Mapped[str | None] = mapped_column(String(128))
    variant: Mapped[str | None] = mapped_column(String(128))
    split: Mapped[str | None] = mapped_column(String(16))
    source: Mapped[str] = mapped_column(String(32))
    data_origin: Mapped[str] = mapped_column(String(16), default="real")
    relative_path: Mapped[str | None] = mapped_column(String(1024))
    sha256: Mapped[str] = mapped_column(String(64))
    label_status: Mapped[str] = mapped_column(String(32), default="unmapped")
    training_eligible: Mapped[bool] = mapped_column(Boolean, default=False)
    ineligible_reason: Mapped[str | None] = mapped_column(String(512))
    confirmed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    governance_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SamplePattern(CreatedAtMixin, Base):
    __tablename__ = "sample_patterns"
    __table_args__ = (
        CheckConstraint("label_role IN ('primary','secondary','candidate')", name="label_role"),
        CheckConstraint(
            "confirmation_status IN ('pending','confirmed','rejected')", name="confirmation_status"
        ),
        Index("ix_sample_patterns_pattern_role_status", "pattern_id", "label_role", "confirmation_status"),
        Index(
            "uq_sample_patterns_active_primary",
            "sample_id",
            unique=True,
            sqlite_where=text("label_role = 'primary' AND deleted_at IS NULL"),
            postgresql_where=text("label_role = 'primary' AND deleted_at IS NULL"),
        ),
    )

    sample_id: Mapped[str] = mapped_column(
        ForeignKey("samples.id", ondelete="RESTRICT"), primary_key=True
    )
    pattern_id: Mapped[str] = mapped_column(
        ForeignKey("patterns.id", ondelete="RESTRICT"), primary_key=True
    )
    label_role: Mapped[str] = mapped_column(String(16), primary_key=True)
    mapping_source: Mapped[str] = mapped_column(String(32))
    confirmation_status: Mapped[str] = mapped_column(String(16), default="pending")
    confirmed_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ModelDatasetItem(CreatedAtMixin, Base):
    __tablename__ = "model_dataset_items"
    __table_args__ = (
        CheckConstraint("split IN ('train','validation','test')", name="split"),
        Index("ix_model_dataset_items_pattern_split", "primary_pattern_id", "split"),
        Index("ix_model_dataset_items_physical_split", "physical_tile_id", "split"),
        Index("ix_model_dataset_items_capture_split", "capture_batch_id", "split"),
        Index("ix_model_dataset_items_manifest_hash", "dataset_manifest_hash"),
    )

    model_version_id: Mapped[str] = mapped_column(
        ForeignKey("model_versions.id", ondelete="RESTRICT"), primary_key=True
    )
    sample_id: Mapped[str] = mapped_column(
        ForeignKey("samples.id", ondelete="RESTRICT"), primary_key=True
    )
    split: Mapped[str] = mapped_column(String(16))
    sample_sha256: Mapped[str] = mapped_column(String(64))
    asset_sha256: Mapped[str] = mapped_column(String(64))
    primary_pattern_id: Mapped[str] = mapped_column(ForeignKey("patterns.id", ondelete="RESTRICT"))
    physical_tile_id: Mapped[str | None] = mapped_column(String(128))
    capture_batch_id: Mapped[str | None] = mapped_column(String(128))
    variant: Mapped[str | None] = mapped_column(String(128))
    dataset_manifest_hash: Mapped[str] = mapped_column(String(64))
    source_confirmation_action_id: Mapped[str | None] = mapped_column(
        ForeignKey("review_actions.id", ondelete="RESTRICT")
    )


class ExternalReviewJob(TimestampMixin, Base):
    __tablename__ = "external_review_jobs"
    __table_args__ = (
        UniqueConstraint("adapter_type", "idempotency_key", name="uq_external_review_jobs_adapter_key"),
        CheckConstraint("adapter_type IN ('local','http')", name="adapter_type"),
        CheckConstraint(
            "status IN ('pending','submitted','running','succeeded','failed','timed_out','cancelled','superseded')",
            name="status",
        ),
        CheckConstraint("lock_version >= 0", name="lock_version"),
        Index("ix_external_review_jobs_status_retry", "status", "next_retry_at"),
        Index("ix_external_review_jobs_task_created", "task_id", "created_at"),
        Index("ix_external_review_jobs_request_hash", "request_hash"),
        Index(
            "uq_external_review_jobs_external_id",
            "adapter_type",
            "external_job_id",
            unique=True,
            sqlite_where=text("external_job_id IS NOT NULL"),
            postgresql_where=text("external_job_id IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    task_id: Mapped[str] = mapped_column(ForeignKey("recognition_tasks.id", ondelete="RESTRICT"))
    attempt_id: Mapped[str] = mapped_column(ForeignKey("recognition_attempts.id", ondelete="RESTRICT"))
    asset_version_id: Mapped[str] = mapped_column(ForeignKey("asset_versions.id", ondelete="RESTRICT"))
    schema_version: Mapped[str] = mapped_column(String(32), default="review.v1")
    adapter_type: Mapped[str] = mapped_column(String(16), default="local")
    external_job_id: Mapped[str | None] = mapped_column(String(128))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    timeout_ms: Mapped[int] = mapped_column(Integer)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    request_deadline_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    callback_credential_hash: Mapped[str | None] = mapped_column(String(64))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    last_request_id: Mapped[str | None] = mapped_column(String(36))
    response_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lock_version: Mapped[int] = mapped_column(Integer, default=0)


class IdempotencyRecord(CreatedAtMixin, Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("user_id", "operation", "idempotency_key", name="uq_idempotency_records_scope"),
        Index("ix_idempotency_records_expires_at", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    operation: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    resource_type: Mapped[str | None] = mapped_column(String(64))
    resource_id: Mapped[str | None] = mapped_column(String(36))
    response_status: Mapped[int] = mapped_column(Integer)
    response_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ExportJob(CreatedAtMixin, Base):
    __tablename__ = "export_jobs"
    __table_args__ = (
        UniqueConstraint("requester_user_id", "idempotency_key", name="uq_export_jobs_requester_key"),
        CheckConstraint("format IN ('json','csv','zip')", name="format"),
        CheckConstraint(
            "status IN ('pending','running','succeeded','failed','expired')", name="status"
        ),
        Index("ix_export_jobs_requester_created", "requester_user_id", "created_at"),
        Index("ix_export_jobs_status_expires", "status", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    requester_user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    format: Mapped[str] = mapped_column(String(16))
    scope_type: Mapped[str] = mapped_column(String(32))
    scope_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    request_hash: Mapped[str] = mapped_column(String(64))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    result_asset_id: Mapped[str | None] = mapped_column(ForeignKey("assets.id", ondelete="RESTRICT"))
    row_count: Mapped[int] = mapped_column(Integer, default=0)
    file_count: Mapped[int] = mapped_column(Integer, default=0)
    byte_size: Mapped[int] = mapped_column(BigInteger, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(36))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        CheckConstraint("result IN ('success','denied','failure')", name="result"),
        Index("ix_audit_logs_occurred_at", "occurred_at"),
        Index("ix_audit_logs_actor_occurred", "actor_user_id", "occurred_at"),
        Index("ix_audit_logs_resource_occurred", "resource_type", "resource_id", "occurred_at"),
        Index("ix_audit_logs_request_id", "request_id"),
        Index("ix_audit_logs_action_result", "action", "result"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    actor_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    actor_role_snapshot: Mapped[str | None] = mapped_column(String(16))
    action: Mapped[str] = mapped_column(String(64))
    resource_type: Mapped[str | None] = mapped_column(String(64))
    resource_id: Mapped[str | None] = mapped_column(String(36))
    request_id: Mapped[str] = mapped_column(String(36))
    result: Mapped[str] = mapped_column(String(16))
    error_code: Mapped[str | None] = mapped_column(String(64))
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    source_summary: Mapped[str | None] = mapped_column(String(256))