"""样本级参考解析：同款异地样本清单与最相似样本展示字段。"""
from __future__ import annotations

import uuid

import cv2
import numpy as np
import pytest
from sqlalchemy import delete

from app.models import Asset, Candidate, Pattern, Sample, SamplePattern
from app.services.patterns import all_samples_by_pattern, reference_samples_by_pattern
from app.services.tasks import _candidate_dict


def _asset(storage_key: str, sha256: str, filename: str) -> Asset:
    return Asset(
        id=str(uuid.uuid4()),
        storage_key=storage_key,
        original_filename=filename,
        media_type="image/png",
        detected_format="png",
        byte_size=1024,
        sha256=sha256,
        kind="original",
        status="active",
    )


def _sample(asset: Asset, archive_no: str, site_name: str, ref: bool) -> Sample:
    return Sample(
        id=str(uuid.uuid4()),
        asset_id=asset.id,
        physical_tile_id=archive_no,
        split="train",
        source="library",
        data_origin="real",
        relative_path=f"款031/{archive_no}.png",
        sha256=asset.sha256,
        label_status="confirmed",
        training_eligible=True,
        governance_json={
            "site_name": site_name,
            "site_code": archive_no.split("-")[2],
            "reference_image": ref,
        },
    )


@pytest.fixture()
def pattern_with_other_site_samples(_migrated_database: None):
    from app.db.session import SessionLocal

    pattern = Pattern(
        id=str(uuid.uuid4()), code=f"T{uuid.uuid4().hex[:8].upper()}", name="测试款"
    )
    assets = [
        _asset(f"assets/original/{uuid.uuid4().hex}.png", uuid.uuid4().hex + "0" * 32, "a.png"),
        _asset(f"assets/original/{uuid.uuid4().hex}.png", uuid.uuid4().hex + "0" * 32, "b.png"),
        _asset(f"assets/original/{uuid.uuid4().hex}.png", uuid.uuid4().hex + "0" * 32, "c.png"),
    ]
    samples = [
        _sample(assets[0], "031-1-008-01-1", "新华书店", True),
        _sample(assets[1], "031-1-008-01-1", "新华书店", False),
        _sample(assets[2], "031-1-104-00-1", "陈慈黉故居", False),
    ]
    with SessionLocal() as session, session.begin():
        session.add(pattern)
        session.add_all(assets)
        session.add_all(samples)
        session.flush()
        session.add_all(
            SamplePattern(
                sample_id=sample.id,
                pattern_id=pattern.id,
                label_role="primary",
                mapping_source="import",
                confirmation_status="confirmed",
            )
            for sample in samples
        )
    try:
        yield pattern, samples
    finally:
        with SessionLocal() as session, session.begin():
            session.execute(
                delete(SamplePattern).where(SamplePattern.pattern_id == pattern.id)
            )
            session.execute(delete(Sample).where(Sample.id.in_([s.id for s in samples])))
            session.execute(delete(Asset).where(Asset.id.in_([a.id for a in assets])))
            session.execute(delete(Pattern).where(Pattern.id == pattern.id))


def test_all_samples_by_pattern_keeps_other_site_samples(pattern_with_other_site_samples):
    from app.db.session import SessionLocal

    pattern, samples = pattern_with_other_site_samples
    with SessionLocal() as session:
        grouped = all_samples_by_pattern(session, [pattern.id])
        references = reference_samples_by_pattern(session, [pattern.id])

    found = grouped[pattern.id]
    assert [sample.physical_tile_id for sample, _ in found] == [
        "031-1-008-01-1",
        "031-1-008-01-1",
        "031-1-104-00-1",
    ]
    assert {sample.physical_tile_id for sample, _ in found} == {
        "031-1-008-01-1",
        "031-1-104-00-1",
    }
    # 旧的按款参考图席位不变：仍只取 reference_image=true 的那张
    reference_sample, _ = references[pattern.id]
    assert reference_sample.id == samples[0].id


def test_candidate_dict_prefers_nearest_sample():
    pattern = Pattern(id=str(uuid.uuid4()), code="031", name="闽南花砖·款031")
    candidate = Candidate(
        id=str(uuid.uuid4()),
        attempt_id=str(uuid.uuid4()),
        pattern_id=pattern.id,
        rank=1,
        distance=10.0,
        distance_squared=100.0,
        margin=3.0,
        gate_passed=True,
        evidence_json={
            "nearest_sample": {
                "sample_id": "sample-104",
                "asset_id": "asset-104",
                "archive_no": "031-1-104-00-1",
                "site_name": "陈慈黉故居（来源声称）",
                "original_filename": "031-1-104-00-1.png",
                "distance": 0.0,
                "distance_squared": 0.0,
                "matched_by": "sha256",
                "is_exact_match": True,
            },
            "pattern_samples": [
                {
                    "sample_id": "sample-104",
                    "asset_id": "asset-104",
                    "archive_no": "031-1-104-00-1",
                    "site_name": "陈慈黉故居（来源声称）",
                    "distance": 0.0,
                    "distance_squared": 0.0,
                    "matched_by": "sha256",
                },
                {
                    "sample_id": "sample-008",
                    "asset_id": "asset-008",
                    "archive_no": "031-1-008-01-1",
                    "site_name": "厦门·新华书店（地址待核）",
                    "distance": 15.3,
                    "distance_squared": 234.09,
                    "matched_by": "feature",
                },
            ],
        },
    )

    data = _candidate_dict(candidate, pattern, None)

    assert data["reference_sample_id"] == "sample-104"
    assert data["reference_asset_id"] == "asset-104"
    assert data["reference_archive_no"] == "031-1-104-00-1"
    assert data["reference_site_name"] == "陈慈黉故居（来源声称）"
    assert data["reference_image_url"] == "/api/v1/assets/asset-104/content"
    assert data["nearest_sample"]["is_exact_match"] is True
    assert len(data["pattern_samples"]) == 2
    assert data["pattern_samples"][1]["image_url"] == "/api/v1/assets/asset-008/content"


def test_candidate_dict_falls_back_to_pattern_reference():
    pattern = Pattern(id=str(uuid.uuid4()), code="031", name="闽南花砖·款031")
    asset = _asset("assets/original/fallback.png", "f" * 64, "fallback.png")
    sample = _sample(asset, "031-1-008-01-1", "新华书店", True)
    candidate = Candidate(
        id=str(uuid.uuid4()),
        attempt_id=str(uuid.uuid4()),
        pattern_id=pattern.id,
        rank=1,
        distance=10.0,
        distance_squared=100.0,
        margin=3.0,
        gate_passed=True,
        evidence_json={"pattern_samples": []},
    )

    data = _candidate_dict(candidate, pattern, (sample, asset))

    assert data["reference_sample_id"] == sample.id
    assert data["reference_image_url"] == f"/api/v1/patterns/{pattern.id}/reference-image"
    assert data["reference_archive_no"] == "031-1-008-01-1"
    assert data["nearest_sample"] is None
    assert data["pattern_samples"] == []


def test_snapshot_evidence_excludes_sample_details():
    from app.services.external_reviews import snapshot_candidate_evidence

    evidence = snapshot_candidate_evidence(
        {
            "model_class_label": "lab-1",
            "color_similarity": 0.9,
            "asset_storage_key": "assets/original/x.png",
            "nearest_sample": {"asset_id": "a-1", "distance": 0.0},
            "pattern_samples": [{"asset_id": "a-1"}],
        }
    )

    assert evidence == {"model_class_label": "lab-1", "color_similarity": 0.9}


def test_encode_projected_round_trip(published_model, image_factory):
    from app.algorithms.recognizer import TileRecognizer

    recognizer = TileRecognizer.load(published_model["package_dir"])
    label = published_model["labels"][0]
    image = image_factory(label, "normal")
    first = recognizer.encode_projected(image)
    second = recognizer.encode_projected(image)

    assert first is not None and second is not None
    assert first.shape == (recognizer.pca.output_dim,)
    assert np.all(np.isfinite(first))
    assert recognizer.projected_distance_squared(first, second) == pytest.approx(0.0, abs=1e-9)


def test_encode_projected_returns_none_for_blank_image(published_model):
    from app.algorithms.recognizer import TileRecognizer

    recognizer = TileRecognizer.load(published_model["package_dir"])
    blank = np.full((128, 128, 3), 255, dtype=np.uint8)
    ok, encoded = cv2.imencode(".png", blank)
    assert ok
    assert recognizer.encode_projected(encoded.tobytes()) is None

def test_attach_nearest_samples_writes_top1_evidence(published_model, image_factory):
    import io

    from app.algorithms.recognizer import TileRecognizer
    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.services.audit import AuditService
    from app.services.recognition import RecognitionService, _AttemptContext
    from app.storage.local import LocalStorage

    settings = get_settings()
    storage = LocalStorage(settings)
    recognizer = TileRecognizer.load(published_model["package_dir"])
    labels = published_model["labels"]
    primary = storage.store_image(
        io.BytesIO(image_factory(labels[0], "normal")), f"{labels[0]}-query.png"
    )
    other = storage.store_image(
        io.BytesIO(image_factory(labels[1], "normal")), f"{labels[1]}-other.png"
    )

    pattern = Pattern(
        id=str(uuid.uuid4()), code=f"T{uuid.uuid4().hex[:8].upper()}", name="测试款"
    )
    asset_rows = [
        Asset(
            id=str(uuid.uuid4()),
            storage_key=stored.storage_key,
            original_filename=stored.original_filename,
            media_type=stored.media_type,
            detected_format=stored.detected_format,
            byte_size=stored.byte_size,
            width=stored.width,
            height=stored.height,
            channels=stored.channels,
            color_mode=stored.color_mode,
            has_alpha=stored.has_alpha,
            sha256=stored.sha256,
            kind="original",
            status="active",
        )
        for stored in (primary, other)
    ]
    sample_rows = [
        _sample(asset, f"031-1-00{index + 1}-01-1", f"地点{index + 1}", index == 0)
        for index, asset in enumerate(asset_rows)
    ]

    try:
        with SessionLocal() as session, session.begin():
            session.add(pattern)
            session.add_all(asset_rows)
            session.add_all(sample_rows)
            session.flush()
            session.add_all(
                SamplePattern(
                    sample_id=sample.id,
                    pattern_id=pattern.id,
                    label_role="primary",
                    mapping_source="import",
                    confirmation_status="confirmed",
                )
                for sample in sample_rows
            )

        service = RecognitionService(settings, storage, AuditService())
        context = _AttemptContext(
            attempt_id="attempt-probe",
            task_id="task-probe",
            requested_by="user-probe",
            trigger_type="initial",
            parent_attempt_id=None,
            input_asset_version_id="version-probe",
            input_sha256=primary.sha256,
            asset_storage_key=primary.storage_key,
            model_id="model-probe",
            model_version=recognizer.model_version,
            model_storage_key="models/probe",
            artifact_manifest_hash="0" * 64,
            config_id="config-probe",
            config_snapshot={},
            model_manifest={"class_labels": list(labels)},
            class_pattern_map={},
            is_revision=False,
            revision_return_status=None,
        )
        rows = [{"pattern_id": pattern.id, "rank": 1, "evidence_json": {}}]
        service._attach_nearest_samples(context, recognizer, rows)

        evidence = rows[0]["evidence_json"]
        nearest = evidence["nearest_sample"]
        assert nearest["sample_id"] == sample_rows[0].id
        assert nearest["matched_by"] == "sha256"
        assert nearest["distance"] == 0.0
        assert nearest["site_name"] == "地点1"
        assert len(evidence["pattern_samples"]) == 2
    finally:
        storage.delete(primary.storage_key)
        storage.delete(other.storage_key)
        with SessionLocal() as session, session.begin():
            session.execute(
                delete(SamplePattern).where(SamplePattern.pattern_id == pattern.id)
            )
            session.execute(
                delete(Sample).where(Sample.id.in_([s.id for s in sample_rows]))
            )
            session.execute(
                delete(Asset).where(Asset.id.in_([a.id for a in asset_rows]))
            )
            session.execute(delete(Pattern).where(Pattern.id == pattern.id))
