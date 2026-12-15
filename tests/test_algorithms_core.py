"""算法层单元测试：几何校验、预处理、协方差、距离度量、数据集与评估。

这些是纯计算模块，不依赖数据库与 HTTP；用于锁定算法契约并覆盖异常分支。
"""
from __future__ import annotations

import io
import math

import numpy as np
import pytest
from PIL import Image

from app.algorithms.config import (
    CovarianceConfig,
    DistanceConfig,
    ImageConfig,
    ThresholdConfig,
)
from app.algorithms.covariance import SharedCovariance, fit_shared_covariance
from app.algorithms.dataset import (
    SampleRecord,
    assert_isolation,
    build_dataset_manifest,
    check_isolation,
    require_real_mapping_manifest,
)
from app.algorithms.distance import DistanceRanker, apply_gate_to_candidates
from app.algorithms.dto import Candidate
from app.algorithms.errors import (
    AlgorithmError,
    CovarianceUnstableError,
    DatasetIsolationError,
    GeometryValidationError,
    ImageDecodeError,
    ImagePixelLimitError,
    ImageTooLargeError,
    ImageUnsupportedError,
    OperationRenderError,
    RealDataMappingRequiredError,
)
from app.algorithms.evaluation import (
    PredictionRecord,
    apply_thresholds,
    compute_metrics,
    nearest_rank,
)
from app.algorithms.geometry import (
    has_self_intersection,
    normalize,
    denormalize,
    segments_intersect,
    validate_point,
    validate_polygon,
    validate_quad,
    validate_rect,
)
from app.algorithms.operations import render_operation_chain, suggest_perspective
from app.algorithms.preprocessing import (
    decode_source,
    prepare_working_image,
    source_from_array,
)


def _png_bytes(image: Image.Image, **kwargs) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", **kwargs)
    return buffer.getvalue()


def _sample(
    sample_id: str,
    pattern: str,
    physical: str,
    batch: str,
    split: str,
    *,
    is_unknown: bool = False,
    variant: str = "normal",
    origin: str = "synthetic",
) -> SampleRecord:
    return SampleRecord(
        sample_id=sample_id,
        pattern_id=pattern,
        physical_tile_id=physical,
        capture_batch_id=batch,
        split=split,
        variant=variant,
        data_origin=origin,
        is_unknown=is_unknown,
    )


def _candidate(pattern: str, rank: int, distance: float, margin: float | None, passed: bool) -> Candidate:
    return Candidate(
        pattern_id=pattern,
        rank=rank,
        distance=distance,
        distance_squared=distance**2,
        margin=margin,
        similarity_score=math.exp(-0.05 * distance**2),
        gate_passed=passed,
        model_version="m1",
        config_version="c1",
        evidence={},
    )


# ---------------------------------------------------------------- geometry


def test_validate_rect_normalizes_and_clamps():
    result = validate_rect({"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.4})
    assert result == pytest.approx({"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.4})


@pytest.mark.parametrize(
    "bad",
    [
        {"x": 0.1, "y": 0.2, "width": 0.0, "height": 0.4},
        {"x": -0.1, "y": 0.2, "width": 0.3, "height": 0.4},
        {"x": 0.1, "y": 0.2, "width": 0.95, "height": 0.4},
        {"x": 0.1, "y": 0.2, "width": 0.3},
        {"x": True, "y": 0.2, "width": 0.3, "height": 0.4},
        [0.1, 0.2, 0.3, 0.4],
    ],
)
def test_validate_rect_rejects_invalid(bad):
    with pytest.raises(GeometryValidationError):
        validate_rect(bad)


def test_validate_point_rejects_non_finite_and_out_of_range():
    assert validate_point([0, 1]) == (0.0, 1.0)
    for bad in ([float("nan"), 0.5], [1.5, 0.5], ["0", 0.5], [True, 0.5], [0.1]):
        with pytest.raises(GeometryValidationError):
            validate_point(bad)


def test_validate_quad_accepts_convex_clockwise_quad():
    quad = validate_quad([[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]])
    assert quad[0] == (0.1, 0.1)
    assert quad[2] == (0.9, 0.9)


def test_validate_quad_rejects_degenerate_cases():
    with pytest.raises(GeometryValidationError):
        validate_quad([[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]])
    with pytest.raises(GeometryValidationError):
        validate_quad([[0.1, 0.1], [0.1, 0.1], [0.9, 0.9], [0.1, 0.9]])
    with pytest.raises(GeometryValidationError):
        # 顺序反了（逆时针）导致有向面积为负
        validate_quad([[0.1, 0.1], [0.1, 0.9], [0.9, 0.9], [0.9, 0.1]])
    with pytest.raises(GeometryValidationError):
        # 凹四边形
        validate_quad([[0.0, 0.0], [1.0, 0.0], [0.5, 0.2], [0.0, 1.0]])


def test_validate_polygon_rejects_self_intersection_and_collinear():
    triangle = validate_polygon([[0.1, 0.1], [0.8, 0.1], [0.4, 0.8]])
    assert len(triangle) == 3
    with pytest.raises(GeometryValidationError):
        validate_polygon([[0.1, 0.1], [0.9, 0.9], [0.9, 0.1], [0.1, 0.9]])
    with pytest.raises(GeometryValidationError):
        validate_polygon([[0.1, 0.1], [0.5, 0.5], [0.9, 0.9]])
    with pytest.raises(GeometryValidationError):
        validate_polygon([[0.1, 0.1], [0.2, 0.2]])


def test_segment_and_self_intersection_helpers():
    assert segments_intersect((0, 0), (1, 1), (0, 1), (1, 0))
    assert not segments_intersect((0, 0), (0.2, 0), (1, 1), (1, 0.5))
    assert has_self_intersection([(0.1, 0.1), (0.9, 0.9), (0.9, 0.1), (0.1, 0.9)])
    assert not has_self_intersection([(0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)])


def test_normalize_denormalize_roundtrip_and_guard():
    points = [(0.1, 0.2), (0.5, 0.6)]
    pixels = denormalize(points, 200, 100)
    assert pixels[0] == pytest.approx((20.0, 20.0))
    restored = normalize(pixels, 200, 100)
    for got, expected in zip(restored, points):
        assert got == pytest.approx(expected)
    with pytest.raises(GeometryValidationError):
        normalize(points, 0, 100)


# ------------------------------------------------------------ preprocessing


def test_decode_source_accepts_png_and_reports_format():
    source = decode_source(_png_bytes(Image.new("RGB", (32, 24), (10, 20, 30))), ImageConfig())
    assert source.source_format == "PNG"
    assert source.image.size == (32, 24)
    assert source.image.mode == "RGB"
    assert source.had_alpha is False


def test_decode_source_keeps_alpha_and_detects_grayscale():
    rgba = decode_source(_png_bytes(Image.new("RGBA", (16, 16), (1, 2, 3, 0))), ImageConfig())
    assert rgba.image.mode == "RGBA"
    assert rgba.had_alpha is True
    gray = decode_source(_png_bytes(Image.new("L", (16, 16), 128)), ImageConfig())
    assert gray.grayscale_source is True


def test_decode_source_rejects_non_image_and_oversize():
    with pytest.raises(ImageDecodeError):
        decode_source(b"definitely not an image", ImageConfig())
    with pytest.raises(ImageTooLargeError):
        decode_source(b"0" * 64, ImageConfig(max_bytes=16))


def test_decode_source_rejects_pixel_limit_and_unsupported_format():
    with pytest.raises(ImagePixelLimitError):
        decode_source(
            _png_bytes(Image.new("RGB", (64, 64), (0, 0, 0))),
            ImageConfig(max_pixels=100),
        )
    gif_buffer = io.BytesIO()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(gif_buffer, format="GIF")
    with pytest.raises(ImageUnsupportedError):
        decode_source(gif_buffer.getvalue(), ImageConfig())


def test_decode_source_rejects_multipage_tiff():
    frames = [Image.new("RGB", (16, 16), color) for color in ((1, 2, 3), (4, 5, 6))]
    buffer = io.BytesIO()
    frames[0].save(buffer, format="TIFF", save_all=True, append_images=frames[1:])
    with pytest.raises(ImageUnsupportedError):
        decode_source(buffer.getvalue(), ImageConfig())


def test_source_from_array_validates_shape_and_dtype():
    source = source_from_array(np.zeros((10, 12, 3), dtype=np.uint8))
    assert source.image.size == (12, 10)
    for bad in (np.zeros((10, 12), dtype=np.uint8), np.zeros((10, 12, 3), dtype=np.float32)):
        with pytest.raises(ImageDecodeError):
            source_from_array(bad)


def test_prepare_working_image_scales_and_reports_quality():
    source = source_from_array(np.full((400, 200, 3), 128, dtype=np.uint8))
    working = prepare_working_image(source, ImageConfig(max_working_side=100))
    assert working.rgb.shape == (100, 50, 3)
    assert working.quality.working_scale == pytest.approx(0.25)
    assert working.quality.channels == 3
    assert working.quality.decode_ok is True


def test_prepare_working_image_warns_on_blur_exposure_and_grayscale():
    flat = source_from_array(np.full((64, 64, 3), 255, dtype=np.uint8), grayscale_source=True)
    working = prepare_working_image(flat, ImageConfig())
    codes = {warning.code for warning in working.warnings}
    assert "GRAYSCALE_NO_COLOR_EVIDENCE" in codes
    assert "QUALITY_BLUR_SUSPECTED" in codes
    assert "QUALITY_EXPOSURE_SUSPECTED" in codes
    assert working.quality.overexposed_ratio == pytest.approx(1.0)


def test_prepare_working_image_composites_alpha_on_background():
    rgba = Image.new("RGBA", (20, 20), (0, 0, 0, 0))
    source = decode_source(_png_bytes(rgba), ImageConfig())
    working = prepare_working_image(source, ImageConfig(composite_background=(255, 255, 255)))
    assert working.rgb.shape == (20, 20, 3)
    assert working.rgb[0, 0].tolist() == [255, 255, 255]


# --------------------------------------------------------------- covariance


def test_fit_shared_covariance_produces_pseudo_inverse():
    rng = np.random.default_rng(7)
    residuals = rng.normal(size=(200, 12))
    covariance = fit_shared_covariance(residuals, CovarianceConfig(estimator="oas"))
    assert covariance.dimension == 12
    assert covariance.effective_rank <= 12
    assert covariance.residual_count == 200
    assert np.all(covariance.inverse_eigenvalues > 0)
    d2 = covariance.mahalanobis_squared(np.zeros(12))
    assert d2 == pytest.approx(0.0)


def test_fit_shared_covariance_rejects_invalid_input():
    with pytest.raises(CovarianceUnstableError):
        fit_shared_covariance(np.empty((0, 4)), CovarianceConfig())
    with pytest.raises(CovarianceUnstableError):
        fit_shared_covariance(np.array([[1.0, np.nan]]), CovarianceConfig())
    with pytest.raises(CovarianceUnstableError):
        fit_shared_covariance(np.zeros((10, 3)), CovarianceConfig())


def test_mahalanobis_dimension_mismatch():
    residuals = np.random.default_rng(1).normal(0.0, 1.0, (12, 3))
    covariance = fit_shared_covariance(residuals, CovarianceConfig())
    with pytest.raises(CovarianceUnstableError):
        covariance.mahalanobis_squared(np.zeros(4))


def test_ledoit_wolf_estimator_is_supported():
    rng = np.random.default_rng(3)
    covariance = fit_shared_covariance(rng.normal(size=(50, 5)), CovarianceConfig(estimator="ledoit_wolf"))
    assert covariance.estimator == "ledoit_wolf"
    assert covariance.shrinkage >= 0


# ----------------------------------------------------------------- distance


def _ranker(thresholds: ThresholdConfig | None = None) -> DistanceRanker:
    prototypes = np.array([[0.0, 0.0], [1.0, 1.0], [3.0, 3.0]])
    covariance = fit_shared_covariance(
        np.vstack([np.random.default_rng(2).normal(0, 0.2, (30, 2))]), CovarianceConfig()
    )
    return DistanceRanker(
        prototypes,
        ["a", "b", "c"],
        covariance,
        DistanceConfig(top_k=3, similarity_lambda=0.05),
        thresholds or ThresholdConfig(),
        model_version="m1",
        config_version="c1",
    )


def test_ranker_orders_candidates_and_computes_margin():
    ranker = _ranker()
    candidates = ranker.rank(np.array([0.05, 0.05]))
    assert [candidate.pattern_id for candidate in candidates] == ["a", "b", "c"]
    assert candidates[0].rank == 1
    assert candidates[0].margin == pytest.approx(candidates[1].distance - candidates[0].distance)
    assert candidates[-1].margin is None
    assert candidates[0].similarity_score is not None


def test_ranker_gate_requires_calibrated_thresholds_and_margin():
    uncalibrated = _ranker().rank(np.array([0.0, 0.0]))
    assert all(not candidate.gate_passed for candidate in uncalibrated)

    calibrated = _ranker(ThresholdConfig(tau_distance=10.0, tau_margin=0.0))
    passed = calibrated.rank(np.array([0.0, 0.0]))
    assert passed[0].gate_passed is True
    assert passed[1].gate_passed is False


def test_gate_rejects_missing_margin_and_tight_threshold():
    single = _ranker(ThresholdConfig(tau_distance=10.0, tau_margin=0.0)).rank(
        np.array([0.0, 0.0]), top_k=1
    )
    assert single[0].margin is None
    assert single[0].gate_passed is False

    tight = _ranker(ThresholdConfig(tau_distance=0.001, tau_margin=100.0)).rank(np.array([0.0, 0.0]))
    assert tight[0].gate_passed is False


def test_distance_modes_are_available_and_unknown_mode_rejected():
    ranker = _ranker()
    for mode in ("weighted_mahalanobis", "mahalanobis", "euclidean", "cosine"):
        distances, squared = ranker.compute_distances(np.array([0.0, 0.0]), mode)
        assert distances.shape == (3,)
        assert squared.shape == (3,)
        assert np.all(np.isfinite(distances))
    with pytest.raises(ValueError):
        ranker.compute_distances(np.array([0.0, 0.0]), "manhattan")


def test_cosine_zero_vector_is_defined_and_rank_accepts_evidence():
    ranker = _ranker()
    distances, _ = ranker.compute_distances(np.zeros(2), "cosine")
    assert distances.tolist() == [1.0, 1.0, 1.0]
    candidates = ranker.rank(np.array([0.0, 0.0]), evidence={"source": "unit"})
    assert candidates[0].evidence["source"] == "unit"


def test_ranker_rejects_prototype_label_mismatch():
    covariance = fit_shared_covariance(np.eye(2), CovarianceConfig())
    with pytest.raises(ValueError):
        DistanceRanker(
            np.zeros((2, 2)),
            ["only-one"],
            covariance,
            DistanceConfig(),
            ThresholdConfig(),
            model_version="m1",
            config_version="c1",
        )


def test_apply_gate_to_candidates_resets_non_top1():
    candidates = [
        _candidate("a", 1, 0.1, 1.0, True),
        _candidate("b", 2, 0.5, 0.2, True),
    ]
    apply_gate_to_candidates(candidates, ThresholdConfig(tau_distance=1.0, tau_margin=0.5))
    assert candidates[0].gate_passed is True
    assert candidates[1].gate_passed is False


# ------------------------------------------------------------------ dataset


def test_isolation_detects_cross_split_and_unknown_leakage():
    conflicting = [
        _sample("s1", "p1", "tile-1", "b1", "train"),
        _sample("s2", "p1", "tile-1", "b2", "test"),
        _sample("s3", "u1", "tile-3", "b3", "train", is_unknown=True),
        _sample("s4", "u1", "tile-4", "b3", "test", is_unknown=True),
        _sample("s5", "u2", "tile-5", "b5", "validation", is_unknown=True),
        _sample("s6", "u2", "tile-6", "b6", "test"),
        _sample("s7", "p2", "tile-7", "b7", "bogus"),
    ]
    types = {conflict["type"] for conflict in check_isolation(conflicting)}
    assert {
        "physical_tile_cross_split",
        "capture_batch_cross_split",
        "unknown_label_in_train",
        "unknown_label_also_known",
        "invalid_split",
    } <= types
    with pytest.raises(DatasetIsolationError):
        assert_isolation(conflicting)


def test_isolation_passes_for_clean_split():
    clean = [
        _sample("s1", "p1", "tile-1", "b1", "train"),
        _sample("s2", "p1", "tile-2", "b2", "test"),
        _sample("s3", "u1", "tile-3", "b3", "test", is_unknown=True),
    ]
    assert check_isolation(clean) == []
    assert_isolation(clean)


def test_build_dataset_manifest_is_deterministic_and_counts_classes():
    samples = [
        _sample("s2", "p1", "tile-2", "b2", "test"),
        _sample("s1", "p1", "tile-1", "b1", "train"),
        _sample("s3", "u1", "tile-3", "b3", "validation", is_unknown=True),
    ]
    first = build_dataset_manifest(samples, seed=42)
    second = build_dataset_manifest(reversed(samples), seed=42)
    assert first["content_hash"] == second["content_hash"]
    assert first["stats"]["known_class_count"] == 1
    assert first["stats"]["unknown_class_count"] == 1
    assert first["isolation"]["passed"] is True
    assert first["synthetic_warning"]


def test_require_real_mapping_manifest_guards_real_training():
    with pytest.raises(RealDataMappingRequiredError):
        require_real_mapping_manifest(None)
    with pytest.raises(RealDataMappingRequiredError):
        require_real_mapping_manifest({"data_origin": "synthetic", "items": []})
    with pytest.raises(RealDataMappingRequiredError):
        require_real_mapping_manifest(
            {
                "data_origin": "real",
                "items": [{"sample_id": "s1", "pattern_id": "p1"}],
                "isolation": {"checked": True, "passed": True},
            }
        )
    with pytest.raises(DatasetIsolationError):
        require_real_mapping_manifest(
            {
                "data_origin": "real",
                "items": [
                    {
                        "sample_id": "s1",
                        "pattern_id": "p1",
                        "physical_tile_id": "t1",
                        "capture_batch_id": "b1",
                        "split": "train",
                        "source": "x",
                        "sha256": "a" * 64,
                    }
                ],
                "isolation": {"checked": True, "passed": False},
            }
        )


# --------------------------------------------------------------- evaluation


def test_compute_metrics_matches_definitions():
    predictions = [
        PredictionRecord("s1", "a", "test", "normal", False, accepted=True,
                         candidates=[_candidate("a", 1, 0.1, 0.5, True), _candidate("b", 2, 0.6, None, False)]),
        PredictionRecord("s2", "b", "test", "normal", False, accepted=False,
                         candidates=[_candidate("c", 1, 5.0, 0.1, False)]),
        PredictionRecord("s3", "u", "test", "normal", True, accepted=True,
                         candidates=[_candidate("a", 1, 0.1, 0.5, True)]),
        PredictionRecord("s4", "a", "test", "blur_exposure", False, accepted=False, candidates=[]),
    ]
    metrics = compute_metrics(predictions, topk_list=(1, 2))
    assert metrics["counts"]["known"] == 3
    assert metrics["counts"]["unknown"] == 1
    assert metrics["accuracy"] == pytest.approx(1 / 3)
    assert metrics["coverage"] == pytest.approx(1 / 3)
    assert metrics["conditional_accuracy"] == pytest.approx(1.0)
    assert metrics["FAR"] == pytest.approx(1.0)
    assert metrics["FRR"] == pytest.approx(2 / 3)
    assert metrics["topk"]["TopK@1"] == pytest.approx(1 / 3)
    assert metrics["topk"]["TopK@2"] == pytest.approx(1 / 3)
    assert metrics["counts"]["known_without_candidates"] == 1
    assert "per_variant" in metrics


def test_compute_metrics_empty_inputs_are_reported_not_invented():
    metrics = compute_metrics([], topk_list=(1,))
    assert metrics["accuracy"] is None
    assert metrics["FAR"] is None
    assert "FAR 不可报告：无未知类样本" in metrics["notes"]


def test_nearest_rank_and_apply_thresholds():
    assert nearest_rank([], 0.5) is None
    assert nearest_rank([4.0, 1.0, 3.0, 2.0], 0.5) == 2.0
    assert nearest_rank([4.0, 1.0, 3.0, 2.0], 0.95) == 4.0

    low = PredictionRecord("s1", "a", "test", "normal", False,
                           candidates=[_candidate("a", 1, 0.2, 1.0, False)])
    apply_thresholds([low], ThresholdConfig(tau_distance=1.0, tau_margin=0.5))
    assert low.accepted is True
    assert low.candidates[0].gate_passed is True

    no_margin = PredictionRecord("s2", "a", "test", "normal", False,
                                 candidates=[_candidate("a", 1, 0.2, None, True)])
    apply_thresholds([no_margin], ThresholdConfig(tau_distance=1.0, tau_margin=0.5))
    assert no_margin.accepted is False


# --------------------------------------------------------------- operations


def test_render_operation_chain_crop_and_rotate():
    image = Image.new("RGB", (100, 50), (10, 20, 30))
    cropped, records = render_operation_chain(
        image, [{"type": "crop_rect", "rect": {"x": 0.1, "y": 0.1, "width": 0.5, "height": 0.5}}], ImageConfig()
    )
    assert cropped.size == (50, 25)
    assert records[0].type == "crop_rect"

    rotated, records = render_operation_chain(image, [{"type": "rotate_90", "quarter_turns": 1}], ImageConfig())
    assert rotated.size == (50, 100)
    assert records[0].params["quarter_turns"] == 1


def test_render_operation_chain_mask_and_perspective():
    image = Image.new("RGB", (60, 60), (200, 200, 200))
    masked, _ = render_operation_chain(
        image,
        [{"type": "mask_rect", "mode": "remove",
          "rect": {"x": 0.0, "y": 0.0, "width": 0.5, "height": 0.5}}],
        ImageConfig(),
    )
    assert masked.mode == "RGBA"
    assert masked.getpixel((5, 5))[3] == 0
    assert masked.getpixel((40, 40))[3] == 255

    rectified, records = render_operation_chain(
        image,
        [{"type": "perspective_rectify",
          "source_quad": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
          "output_size": {"width": 40, "height": 40}}],
        ImageConfig(),
    )
    assert rectified.size == (40, 40)
    assert records[0].params["output_size"] == {"width": 40, "height": 40}


def test_render_operation_chain_rejects_invalid_operations():
    image = Image.new("RGB", (10, 10))
    with pytest.raises(GeometryValidationError):
        render_operation_chain(image, [{"type": "bogus"}], ImageConfig())
    with pytest.raises(GeometryValidationError):
        render_operation_chain(image, ["not-a-dict"], ImageConfig())
    with pytest.raises(OperationRenderError):
        render_operation_chain(
            image,
            [{"type": "crop_rect", "rect": {"x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0}}],
            ImageConfig(max_render_pixels=1),
        )


def test_audit_only_operation_does_not_change_pixels():
    image = Image.new("RGB", (10, 10), (1, 2, 3))
    output, records = render_operation_chain(
        image,
        [{"type": "perspective_suggestion_applied", "suggestion_id": "s-1",
          "source_quad": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]}],
        ImageConfig(),
    )
    assert output.size == image.size
    assert records[0].audit_only is True


def test_suggest_perspective_returns_warning_for_flat_image():
    suggestion, warnings = suggest_perspective(Image.new("RGB", (64, 64), (128, 128, 128)))
    assert suggestion is None
    assert warnings and warnings[0].code == "PERSPECTIVE_SUGGESTION_UNAVAILABLE"