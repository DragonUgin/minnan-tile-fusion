#!/usr/bin/env python3
"""SYNTHETIC_ONLY 合成评估脚本。

默认完整流程：生成合成数据 → 训练 → validation 标定并冻结阈值 →
test 主路线 + 欧氏/余弦/无权重马氏基线 + 可选消融 → JSON/CSV 报告。
--model-dir 可评估既有合成模型包：按相同 seed/参数重建数据集并校验
content_hash 一致，测试集仅运行模型冻结阈值。
报告默认写 var/evaluation/<唯一目录>，不覆盖历史；失败退出码非零。
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.algorithms import (  # noqa: E402
    CALIBRATION_RULE,
    SYNTHETIC_ONLY_WARNING,
    AlgorithmConfig,
    AlgorithmError,
    SyntheticDatasetGenerator,
    ThresholdConfig,
    TileRecognizer,
    apply_thresholds,
    build_dataset_manifest,
    calibrate_thresholds,
    canonical_hash,
    compute_metrics,
    create_report_dir,
    flatten_metrics,
    library_versions,
    predict_samples,
    seed_everything,
    timing_summary,
    write_evaluation_outputs,
)
from app.algorithms.recognizer import ALGORITHM_VERSION  # noqa: E402

BASELINES = {
    "baseline:euclidean": "euclidean",
    "baseline:cosine": "cosine",
    "baseline:mahalanobis_gi": "mahalanobis",
}
ABLATION_NAMES = ("no_color", "no_pyramid", "sift", "no_pca")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", default=None, help="既有合成模型包目录（可选）")
    parser.add_argument(
        "--config",
        default=str(PROJECT_ROOT / "configs" / "algorithm.synthetic.example.json"),
        help="无 --model-dir 时用于现场训练的配置",
    )
    parser.add_argument("--output-root", default=str(PROJECT_ROOT / "var" / "evaluation"))
    parser.add_argument("--seed", type=int, default=1234)
    parser.add_argument("--image-size", type=int, default=192)
    parser.add_argument("--known-classes", type=int, default=8)
    parser.add_argument("--unknown-classes", type=int, default=2)
    parser.add_argument("--train-tiles", type=int, default=3)
    parser.add_argument("--validation-tiles", type=int, default=1)
    parser.add_argument("--test-tiles", type=int, default=1)
    parser.add_argument("--far-ceiling", type=float, default=None)
    parser.add_argument(
        "--ablations",
        default="",
        help=f"逗号分隔消融项：{','.join(ABLATION_NAMES)}；默认不跑消融",
    )
    return parser.parse_args()


def _ablation_config(base: AlgorithmConfig, name: str) -> AlgorithmConfig:
    config = copy.deepcopy(base)
    if name == "no_color":
        config.color.enabled = False
    elif name == "no_pyramid":
        config.pyramid.levels = (1,)
        config.pyramid.level_weights = (1.0,)
    elif name == "sift":
        config.sift.descriptor_type = "sift"
    elif name == "no_pca":
        config.pca.enabled = False
    else:
        raise ValueError(f"未知消融项: {name}（可选 {ABLATION_NAMES}）")
    config.thresholds = ThresholdConfig(far_ceiling=base.thresholds.far_ceiling)
    config.config_version = f"{base.config_version}-ablation-{name}"
    config.validate()
    return config


def main() -> int:
    args = parse_args()
    print("=" * 72)
    print(SYNTHETIC_ONLY_WARNING)
    print("=" * 72)
    ablations = [name for name in args.ablations.split(",") if name]
    for name in ablations:
        if name not in ABLATION_NAMES:
            raise ValueError(f"未知消融项: {name}（可选 {ABLATION_NAMES}）")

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
    dataset_manifest = build_dataset_manifest(
        samples, seed=args.seed, generator_params=generation_params
    )
    far_ceiling = args.far_ceiling
    if args.model_dir:
        recognizer = TileRecognizer.load(args.model_dir)
        expected_hash = recognizer.manifest.get("dataset_manifest_hash")
        if expected_hash != dataset_manifest["content_hash"]:
            print(
                "数据集复现校验失败：--seed/类别数/实物数/图像尺寸等参数须与训练时一致。\n"
                f"模型记录 hash={expected_hash}\n本次生成 hash={dataset_manifest['content_hash']}",
                file=sys.stderr,
            )
            return 3
        model_source = {"kind": "loaded", "model_dir": str(args.model_dir)}
        if far_ceiling is None:
            far_ceiling = recognizer.thresholds.far_ceiling
    else:
        config = AlgorithmConfig.from_json_file(args.config)
        if far_ceiling is None:
            far_ceiling = config.thresholds.far_ceiling
        recognizer = TileRecognizer.build(
            samples, config, dataset_manifest=dataset_manifest
        )
        val_for_freeze = predict_samples(
            recognizer, [s for s in samples if s.split == "validation"]
        )
        calibration = calibrate_thresholds(val_for_freeze, far_ceiling=far_ceiling)
        if calibration.best is not None:
            recognizer.set_thresholds(
                ThresholdConfig(
                    tau_distance=calibration.best["tau_distance"],
                    tau_margin=calibration.best["tau_margin"],
                    far_ceiling=far_ceiling,
                    calibration_version="validation-grid/v1",
                ),
                calibration={
                    **calibration.to_dict(),
                    "split": "validation",
                    "dataset_manifest_hash": dataset_manifest["content_hash"],
                },
            )
        else:
            print("警告：validation 无满足 FAR 上限组合，主路线保持未标定（全部拒识）")
        model_source = {"kind": "built_in_memory"}

    val_samples = [s for s in samples if s.split == "validation"]
    test_samples = [s for s in samples if s.split == "test"]
    report_dir = create_report_dir(args.output_root)
    if model_source["kind"] == "built_in_memory":
        recognizer.save(report_dir / "model_package")
        model_source["model_dir"] = str(report_dir / "model_package")

    # 主路线：测试集仅运行冻结阈值；validation 网格仅用于阈值敏感性报告
    val_primary = predict_samples(recognizer, val_samples)
    sensitivity = calibrate_thresholds(val_primary, far_ceiling=far_ceiling)
    test_primary = predict_samples(recognizer, test_samples)
    apply_thresholds(test_primary, recognizer.thresholds)
    primary_metrics = compute_metrics(test_primary)

    predictions_by_mode = {"primary": test_primary}
    baselines_report: dict = {}
    for name, mode in BASELINES.items():
        val_pred = predict_samples(recognizer, val_samples, distance_mode=mode)
        calibration = calibrate_thresholds(val_pred, far_ceiling=far_ceiling)
        if calibration.best is not None:
            thresholds = ThresholdConfig(
                tau_distance=calibration.best["tau_distance"],
                tau_margin=calibration.best["tau_margin"],
                far_ceiling=far_ceiling,
                calibration_version="validation-grid/v1",
            )
        else:
            thresholds = ThresholdConfig(far_ceiling=far_ceiling)  # 未标定：全拒识
        test_pred = predict_samples(recognizer, test_samples, distance_mode=mode)
        apply_thresholds(test_pred, thresholds)
        baselines_report[name] = {
            "mode": mode,
            "calibration": calibration.to_dict(),
            "metrics": compute_metrics(test_pred),
        }
        predictions_by_mode[name] = test_pred

    ablations_report: dict = {}
    for name in ablations:
        print(f"运行消融：{name}（相同数据划分/预处理/评估代码，重新训练）")
        ab_config = _ablation_config(recognizer.config, name)
        ab_recognizer = TileRecognizer.build(
            samples,
            ab_config,
            model_version=f"{recognizer.model_version}-ablation-{name}",
            dataset_manifest=dataset_manifest,
        )
        val_pred = predict_samples(ab_recognizer, val_samples)
        calibration = calibrate_thresholds(val_pred, far_ceiling=far_ceiling)
        if calibration.best is not None:
            thresholds = ThresholdConfig(
                tau_distance=calibration.best["tau_distance"],
                tau_margin=calibration.best["tau_margin"],
                far_ceiling=far_ceiling,
                calibration_version="validation-grid/v1",
            )
        else:
            thresholds = ThresholdConfig(far_ceiling=far_ceiling)
        test_pred = predict_samples(ab_recognizer, test_samples)
        apply_thresholds(test_pred, thresholds)
        ablations_report[name] = {
            "calibration": calibration.to_dict(),
            "metrics": compute_metrics(test_pred),
        }
        predictions_by_mode[f"ablation:{name}"] = test_pred

    summary_rows = flatten_metrics("primary", primary_metrics)
    for name, info in baselines_report.items():
        summary_rows.extend(flatten_metrics(name, info["metrics"]))
    for name, info in ablations_report.items():
        summary_rows.extend(flatten_metrics(f"ablation:{name}", info["metrics"]))
    timings = timing_summary(test_primary)
    for stage, info in timings.items():
        for stat in ("p50", "p95", "mean"):
            summary_rows.append(
                {
                    "section": "timing:primary",
                    "metric": f"{stage}:{stat}(ms,n={info['n']})",
                    "value": info[stat],
                }
            )

    report = {
        "report_id": report_dir.name,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "seed": args.seed,
        "generation_params": generation_params,
        "algorithm_version": ALGORITHM_VERSION,
        "model": {
            "model_version": recognizer.model_version,
            "data_origin": recognizer.data_origin,
            "source": model_source,
            "manifest_hash": canonical_hash(recognizer.manifest),
            "dataset_manifest_hash": dataset_manifest["content_hash"],
            "thresholds_frozen": asdict(recognizer.thresholds),
            "calibration": recognizer.manifest.get("calibration"),
            "config": recognizer.config.to_dict(),
        },
        "dataset": {
            "content_hash": dataset_manifest["content_hash"],
            "stats": dataset_manifest["stats"],
            "isolation": dataset_manifest["isolation"],
        },
        "threshold_selection": {
            "rule": CALIBRATION_RULE,
            "far_ceiling": far_ceiling,
            "primary_validation_sensitivity": sensitivity.to_dict(),
            "note": "主路线测试集仅运行模型冻结阈值；基线/消融阈值各自仅在 validation 标定",
        },
        "primary": {
            "mode": "weighted_mahalanobis",
            "metrics": primary_metrics,
            "timings": timings,
            "timing_note": "单进程本地测量，单位 ms；不推断多 worker QPS；P50/P95 为 nearest-rank",
        },
        "baselines": baselines_report,
        "ablations": ablations_report,
        "baseline_note": (
            "基线：PCA 后欧氏、L2 归一化余弦、无权重马氏（G=I）。"
            "组权重未标定时无权重马氏与主路线一致，不虚构提升。"
        ),
        "library_versions": library_versions(),
    }
    write_evaluation_outputs(
        report_dir,
        report,
        predictions_by_mode=predictions_by_mode,
        sweep_rows=sensitivity.rows,
        summary_rows=summary_rows,
    )
    print(f"报告目录：{report_dir}")
    for name, metrics in [("primary", primary_metrics)] + [
        (key, info["metrics"]) for key, info in baselines_report.items()
    ] + [(f"ablation:{key}", info["metrics"]) for key, info in ablations_report.items()]:
        print(
            f"[{name}] Accuracy={metrics['accuracy']} MacroRecall={metrics['macro_recall']} "
            f"Coverage={metrics['coverage']} FAR={metrics['FAR']} FRR={metrics['FRR']} "
            f"KnownMisclassRate={metrics['known_misclass_rate']}"
        )
    print(SYNTHETIC_ONLY_WARNING)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AlgorithmError as exc:
        print(f"评估失败[{exc.code}]：{exc.message}", file=sys.stderr)
        print(json.dumps(exc.details, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
    except Exception as exc:
        print(f"评估失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)