from types import SimpleNamespace

from app.services.cleaning import CleaningService


def _service(backend: str, percent: int) -> CleaningService:
    return CleaningService(
        SimpleNamespace(clean_backend=backend, clean_rollout_percent=percent)
    )


def test_clean_backend_legacy_is_explicit_rollback():
    assert _service("legacy", 100)._backend_for("task-1") == "legacy"


def test_clean_rollout_zero_and_hundred():
    assert _service("v2", 0)._backend_for("task-1") == "legacy"
    assert _service("v2", 100)._backend_for("task-1") == "v2"


def test_clean_rollout_is_deterministic_per_task():
    first = _service("v2", 50)._backend_for("task-1")
    second = _service("v2", 50)._backend_for("task-1")
    assert first == second
    assert first in {"legacy", "v2"}