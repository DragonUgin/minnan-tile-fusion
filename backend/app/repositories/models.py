from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import ModelVersion
from app.repositories.common import Page, paginate


class ModelRepository:
    def list(self, session: Session, page: int, page_size: int, status: str | None, data_origin: str | None) -> Page:
        statement = select(ModelVersion)
        if status:
            statement = statement.where(ModelVersion.status == status)
        if data_origin:
            statement = statement.where(ModelVersion.data_origin == data_origin)
        return paginate(session, statement.order_by(ModelVersion.created_at.desc()), page, page_size)

    def current(self, session: Session) -> ModelVersion | None:
        return session.scalar(select(ModelVersion).where(ModelVersion.is_current.is_(True)))