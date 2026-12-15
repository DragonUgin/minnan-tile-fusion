#!/usr/bin/env python3
"""SYNTHETIC_ONLY 合成模型训练脚本。

生成程序化几何图案数据（不读取/复制任何原始素材），按实物/批次隔离划分，
训练完整 SIFT/RootSIFT → 视觉词典 → TF-IDF SPM BoVW + HSV → PCA →
共享收缩协方差 → 加权马氏 Top-K 模型，在 validation 上标定门控阈值，
产出可被服务端导入/发布的安全模型包（manifest.json + arrays.npz +
dataset_manifest.json + training_report.json）。
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.algorithms import (  # noqa: E402
    SYNTHETIC_ONLY_WARNING,
    AlgorithmConfig,
    AlgorithmError,
    SyntheticDatasetGenerator,
    ThresholdConfig,
    TileRecognizer,
    assert_isolation,
    attach_reports,
    build_dataset_manifest,
    calibrate_thresholds,
    compute_metrics,
    library_versions,
    predict_samples,
    seed_everything,
    timing_summary,
)
from app.algorithms.recognizer import ALGORITHM_VERSION  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        default=str(PROJECT_ROOT / "configs" / "algorithm.synthetic.example.json"),
        help="算法配置 JSON（默认 configs/algorithm.synthetic.example.json）",
    )
    parser.add_argument(
        "--output-root",
        default=str(PROJECT_ROOT / "var" / "models"),
        help="模型包输出根目录（默认 var/models，包目录为模型版本名，不覆盖）",
    )
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--image-size", type=int, default=192)
    parser.add_argument("--known-classes", type=int, default=8)
    parser.add_argument("--unknown-classes", type=int, default=2)
    parser.add_argument("--train-tiles", type=int, default=3)
    parser.add_argument("--validation-tiles", type=int, default=1)
    parser.add_argument("--test-tiles", type=int, default=1)
    parser.add_argument("--far-ceiling", type=float, default=None, help="默认取配置 far_ceiling")
    parser.add_argument("--model-version", default=None, help="缺省自动生成唯一版本号")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    print("=" * 72)
    print(SYNTHETIC_ONLY_WARNING)
    print("=" * 72)
    config = AlgorithmConfig.from_json_file(args.config)
    seed_everything(args.seed)
    generator = SyntheticDatasetGenerator(seed=args.seed, image_size=args.image_size)
    samples = generator.generate(
        n_known_classes=args.known_classes,
        n_unknown_classes=args.unknown_classes,
        train_tiles=args.train_tiles,
        validation_tiles=args.validation_tiles,
        test_tiles=args.test_tiles,
    )
    generation_params = generator.generation_params(
        n_known_classes=args.known_classes,
        n_unknown_classes=args.unknown_classes,
        train_tiles=args.train_tiles,
        validation_tiles=args.validation_tiles,
        test_tiles=args.test_tiles,
    )
    assert_isolation(samples)
    dataset_manifest = build_dataset_manifest(
        samples, seed=args.seed, generator_params=generation_params
    )
    print(
        f"合成样本 {len(samples)} 张；已知类 {dataset_manifest['stats']['known_class_count']} 个；"
        f"隔离检查通过（physical_tile_id/capture_batch_id）"
    )
    recognizer = TileRecognizer.build(
        samples,
        config,
        model_version=args.model_version,
        dataset_manifest=dataset_manifest,
    )
    val_samples = [s for s in samples if s.split == "validation"]
    test_samples = [s for s in samples if s.split == "test"]
    far_ceiling = (
        args.far_ceiling if args.far_ceiling is not None else config.thresholds.far_ceiling
    )
    val_predictions = predict_samples(recognizer, val_samples)
    calibration = calibrate_thresholds(val_predictions, far_ceiling=far_ceiling)
    if calibration.best is not None:
        thresholds = ThresholdConfig(
            tau_distance=calibration.best["tau_distance"],
            tau_margin=calibration.best["tau_margin"],
            far_ceiling=far_ceiling,
            calibration_version="validation-grid/v1",
        )
        recognizer.set_thresholds(
            thresholds,
            calibration={
                **calibration.to_dict(),
                "split": "validation",
                "dataset_manifest_hash": dataset_manifest["content_hash"],
            },
        )
        print(
            f"验证集标定阈值：tau_distance={thresholds.tau_distance:.6f} "
            f"tau_margin={thresholds.tau_margin:.6f}（FAR 上限 {far_ceiling}）"
        )
    else:
        print("警告：validation 无满足 FAR 上限的阈值组合，模型保持未标定，Top-1 不会通过门控")

    output_dir = Path(args.output_root) / recognizer.model_version
    recognizer.save(output_dir)

    test_predictions = predict_samples(recognizer, test_samples)
    test_metrics = compute_metrics(test_predictions)
    report = {
        "title": SYNTHETIC_ONLY_WARNING,
        "synthetic_only": True,
        "synthetic_warning": SYNTHETIC_ONLY_WARNING,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model_version": recognizer.model_version,
        "algorithm_version": ALGORITHM_VERSION,
        "config_version": config.config_version,
        "seed": args.seed,
        "generation_params": generation_params,
        "dataset": {
            "content_hash": dataset_manifest["content_hash"],
            "stats": dataset_manifest["stats"],
            "isolation": dataset_manifest["isolation"],
        },
        "vocabulary": recognizer.manifest["vocabulary"],
        "pca": recognizer.manifest["pca"],
        "covariance": recognizer.manifest["covariance"],
        "training": recognizer.manifest["training"],
        "thresholds_frozen": asdict(recognizer.thresholds),
        "calibration": recognizer.manifest.get("calibration") or calibration.to_dict(),
        "validation_threshold_sensitivity": calibration.rows,
        "test_metrics": test_metrics,
        "timings": timing_summary(test_predictions),
        "library_versions": library_versions(),
    }
    attach_reports(
        output_dir,
        {
            "training_report.json": json.dumps(
                report, ensure_ascii=False, indent=2, sort_keys=True
            ).encode("utf-8")
        },
    )
    print(f"模型包已写出：{output_dir}")
    if test_metrics["counts"]["known"] > 0:
        print(
            "测试集（冻结阈值，仅合成）："
            f"Accuracy={test_metrics['accuracy']:.4f} "
            f"MacroRecall={test_metrics['macro_recall']:.4f} "
            f"Coverage={test_metrics['coverage']:.4f} "
            f"FAR={test_metrics['FAR']} FRR={test_metrics['FRR']:.4f}"
        )
    else:
        print("测试集无已知类样本，指标不可报告")
    print(SYNTHETIC_ONLY_WARNING)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AlgorithmError as exc:
        print(f"训练失败[{exc.code}]：{exc.message}", file=sys.stderr)
        print(json.dumps(exc.details, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
    except Exception as exc:  # 离线脚本：非零退出并给出类型，不伪造成功
        print(f"训练失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)