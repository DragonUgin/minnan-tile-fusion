from types import SimpleNamespace

from app.services.recognition import _decide_match_level


class _Session:
    def __init__(self, parent_pattern_id: str | None):
        self.parent_pattern_id = parent_pattern_id

    def get(self, _model, _pattern_id):
        return SimpleNamespace(parent_pattern_id=self.parent_pattern_id)


def test_match_level_exact_for_db_hit():
    assert _decide_match_level(_Session(None), "DB_HIT", {"code": "P-1"}, []) == "exact"


def test_match_level_same_parent_for_candidate_with_parent():
    assert (
        _decide_match_level(
            _Session("PARENT-1"),
            "DB_MISS",
            None,
            [{"pattern_id": "P-1"}],
        )
        == "same_parent_color_variant"
    )


def test_match_level_none_without_candidates():
    assert _decide_match_level(_Session(None), "DB_MISS", None, []) == "none"