from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.errors import bad_request


@dataclass(frozen=True)
class Page:
    items: list[Any]
    page: int
    page_size: int
    total: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "items": self.items,
            "page": self.page,
            "page_size": self.page_size,
            "total": self.total,
        }


def validate_page(page: int, page_size: int) -> None:
    if page < 1 or page_size < 1 or page_size > 100:
        raise bad_request("VALIDATION_ERROR", "分页参数超出允许范围")


def paginate(session: Session, statement: Select[Any], page: int, page_size: int) -> Page:
    validate_page(page, page_size)
    count_statement = select(func.count()).select_from(statement.order_by(None).subquery())
    total = session.scalar(count_statement) or 0
    items = list(session.scalars(statement.offset((page - 1) * page_size).limit(page_size)).all())
    return Page(items, page, page_size, total)