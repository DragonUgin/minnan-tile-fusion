import contextvars
import logging
import re

request_id_context: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")
_SECRET_PATTERN = re.compile(
    r"(?i)(password|authorization|cookie|session[_-]?token|callback[_-]?secret)\s*[=:]\s*\S+"
)


class RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_context.get() or "-"
        record.msg = _SECRET_PATTERN.sub(r"\1=[REDACTED]", record.getMessage())
        record.args = ()
        return True


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s request_id=%(request_id)s %(message)s")
    )
    handler.addFilter(RequestIdFilter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)