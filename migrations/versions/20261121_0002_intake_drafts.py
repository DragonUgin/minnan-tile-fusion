from collections.abc import Sequence

from alembic import op

revision: str = "20261121_0002"
down_revision: str | None = "20261118_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA_STATEMENTS = [
    "ALTER TABLE recognition_tasks ADD COLUMN intake_description TEXT",
    """CREATE TABLE intake_drafts (
	id VARCHAR(36) NOT NULL,
	task_id VARCHAR(36) NOT NULL,
	attempt_id VARCHAR(36) NOT NULL,
	source_asset_id VARCHAR(36),
	intake_description TEXT,
	proposed_code VARCHAR(64),
	proposed_name VARCHAR(128),
	status VARCHAR(16) NOT NULL,
	reviewer_approved_by VARCHAR(36),
	reviewer_approved_at DATETIME,
	admin_approved_by VARCHAR(36),
	admin_approved_at DATETIME,
	resulting_pattern_id VARCHAR(36),
	decision_note TEXT,
	decided_at DATETIME,
	updated_at DATETIME NOT NULL,
	created_at DATETIME NOT NULL,
	CONSTRAINT pk_intake_drafts PRIMARY KEY (id),
	CONSTRAINT ck_intake_drafts_status CHECK (status IN ('pending','approved','rejected','superseded')),
	CONSTRAINT uq_intake_drafts_task UNIQUE (task_id),
	CONSTRAINT fk_intake_drafts_task FOREIGN KEY(task_id) REFERENCES recognition_tasks (id) ON DELETE RESTRICT,
	CONSTRAINT fk_intake_drafts_attempt FOREIGN KEY(attempt_id) REFERENCES recognition_attempts (id) ON DELETE RESTRICT,
	CONSTRAINT fk_intake_drafts_source_asset FOREIGN KEY(source_asset_id) REFERENCES assets (id) ON DELETE RESTRICT,
	CONSTRAINT fk_intake_drafts_reviewer FOREIGN KEY(reviewer_approved_by) REFERENCES users (id) ON DELETE RESTRICT,
	CONSTRAINT fk_intake_drafts_admin FOREIGN KEY(admin_approved_by) REFERENCES users (id) ON DELETE RESTRICT,
	CONSTRAINT fk_intake_drafts_pattern FOREIGN KEY(resulting_pattern_id) REFERENCES patterns (id) ON DELETE RESTRICT
)""",
    "CREATE INDEX ix_intake_drafts_status_created ON intake_drafts (status, created_at)",
    "CREATE INDEX ix_intake_drafts_created ON intake_drafts (created_at)",
]


def upgrade() -> None:
    for statement in SCHEMA_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS intake_drafts")
    with op.batch_alter_table("recognition_tasks") as batch:
        batch.drop_column("intake_description")