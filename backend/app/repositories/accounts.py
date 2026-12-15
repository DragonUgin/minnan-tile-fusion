from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import SessionRecord, User
from app.repositories.common import Page, paginate


class AccountRepository:
    def by_id(self, session: Session, user_id: str) -> User | None:
        return session.get(User, user_id)

    def by_username(self, session: Session, username_norm: str) -> User | None:
        return session.scalar(select(User).where(User.username_norm == username_norm))

    def list(
        self, session: Session, page: int, page_size: int, role: str | None, status: str | None
    ) -> Page:
        statement = select(User)
        if role:
            statement = statement.where(User.role == role)
        if status:
            statement = statement.where(User.status == status)
        return paginate(session, statement.order_by(User.created_at.desc()), page, page_size)

    def active_admin_count(self, session: Session, excluding_user_id: str | None = None) -> int:
        statement = select(func.count(User.id)).where(User.role == "admin", User.status == "active")
        if excluding_user_id:
            statement = statement.where(User.id != excluding_user_id)
        return session.scalar(statement) or 0

    def session_by_hash(self, session: Session, token_hash: str) -> SessionRecord | None:
        return session.scalar(select(SessionRecord).where(SessionRecord.token_hash == token_hash))