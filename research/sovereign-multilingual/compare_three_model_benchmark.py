#!/usr/bin/env python3
"""Create a rigorously paired three-model ASR report from benchmark CSV artifacts."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

from evaluation_metrics import paired_bootstrap_delta, score_predictions

LANGUAGES = ["as", "bn", "gu", "hi"]


def read_predictions(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(path)
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        raise ValueError(f"prediction CSV is empty: {path}")
    return rows


def keyed(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    out = {}
    for row in rows:
        key = (str(row["config"]), str(row["sample_id"]))
        if key in out:
            raise ValueError(f"duplicate clip key in model predictions: {key}")
        out[key] = row
    return out


def verify_paired_sets(named_rows: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    maps = {name: keyed(rows) for name, rows in named_rows.items()}
    base_name = next(iter(maps))
    base_map = maps[base_name]
    base_keys = set(base_map)
    for name, mapping in maps.items():
        if set(mapping) != base_keys:
            raise ValueError(
                f"{name} has a different clip set: missing={len(base_keys-set(mapping))}, "
                f"extra={len(set(mapping)-base_keys)}"
            )
        for key in base_keys:
            ref = str(base_map[key]["reference"])
            other_ref = str(mapping[key]["reference"])
            if ref != other_ref:
                raise ValueError(f"reference mismatch for {name} clip {key}")
    return {
        "total_clips": len(base_keys),
        "per_language": {
            language: sum(1 for config, _ in base_keys if config == f"{language}_in")
            for language in LANGUAGES
        },
        "sample_ids": {
            f"{language}_in": sorted(
                sample_id for config, sample_id in base_keys if config == f"{language}_in"
            )
            for language in LANGUAGES
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--indic-csv", type=Path, required=True)
    parser.add_argument("--whisper-small-csv", type=Path, required=True)
    parser.add_argument("--whisper-base-csv", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/sovereign-paired-three-model"))
    parser.add_argument("--bootstrap-replicates", type=int, default=2000)
    args = parser.parse_args()

    named_rows = {
        "indicconformer": read_predictions(args.indic_csv),
        "whisper_small": read_predictions(args.whisper_small_csv),
        "whisper_base": read_predictions(args.whisper_base_csv),
    }
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    if manifest.get("dataset_revision") != "70bb2e84b976b7e960aa89f1c648e09c59f894dd":
        raise ValueError("manifest dataset revision does not match pinned FLEURS revision")
    clip_inventory = verify_paired_sets(named_rows)
    expected_manifest = {
        (config, str(sample_id))
        for config, ids in manifest["sample_ids"].items()
        for sample_id in ids
    }
    observed = set(keyed(named_rows["indicconformer"]))
    if observed != expected_manifest:
        raise ValueError("prediction CSV clip set does not match the frozen manifest")

    scores = {}
    for name, rows in named_rows.items():
        # score_predictions adds per-utterance fields; use copies so the same
        # base rows remain available for all paired comparisons.
        clean = [dict(row) for row in rows]
        scores[name] = score_predictions(
            clean,
            LANGUAGES,
            bootstrap_replicates=args.bootstrap_replicates,
            bootstrap_seed=20270101,
        )

    paired = {
        "indicconformer_minus_whisper_small": paired_bootstrap_delta(
            named_rows["indicconformer"],
            named_rows["whisper_small"],
            LANGUAGES,
            bootstrap_replicates=args.bootstrap_replicates,
            bootstrap_seed=20270102,
        ),
        "indicconformer_minus_whisper_base": paired_bootstrap_delta(
            named_rows["indicconformer"],
            named_rows["whisper_base"],
            LANGUAGES,
            bootstrap_replicates=args.bootstrap_replicates,
            bootstrap_seed=20270103,
        ),
        "whisper_small_minus_whisper_base": paired_bootstrap_delta(
            named_rows["whisper_small"],
            named_rows["whisper_base"],
            LANGUAGES,
            bootstrap_replicates=args.bootstrap_replicates,
            bootstrap_seed=20270104,
        ),
    }
    indicative = scores["indicconformer"]["macro_wer"]
    comparisons = []
    for model_name in ("whisper_small", "whisper_base"):
        reference = scores[model_name]["macro_wer"]
        comparisons.append(
            {
                "model": model_name,
                "macro_wer": reference,
                "macro_cer": scores[model_name]["macro_cer"],
                "expected_script_fraction": scores[model_name][
                    "macro_expected_script_letter_fraction"
                ],
                "indicconformer_relative_wer_reduction": (
                    (reference - indicative) / reference if reference > 0 else None
                ),
                "paired_delta": paired[f"indicconformer_minus_{model_name}"],
            }
        )

    summary = {
        "status": "completed",
        "dataset": "google/fleurs",
        "dataset_revision": manifest["dataset_revision"],
        "split": "validation",
        "inventory": clip_inventory,
        "model_scores": scores,
        "paired_differences": paired,
        "comparisons_vs_indicconformer": comparisons,
        "bootstrap_replicates": args.bootstrap_replicates,
        "limitations": (
            "FLEURS validation is predominantly read speech. Even 50 clips per "
            "language is a research benchmark expansion, not a held-out test or "
            "proof of conversational, dialectal, noisy-channel or production quality."
        ),
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (args.output_dir / "comparison.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "model", "macro_wer", "macro_cer",
                "expected_script_fraction",
                "indicconformer_relative_wer_reduction",
                "paired_wer_delta", "paired_wer_delta_ci_lower",
                "paired_wer_delta_ci_upper",
                "probability_indicconformer_better",
            ],
        )
        writer.writeheader()
        for row in comparisons:
            delta = row["paired_delta"]
            writer.writerow(
                {
                    "model": row["model"],
                    "macro_wer": row["macro_wer"],
                    "macro_cer": row["macro_cer"],
                    "expected_script_fraction": row["expected_script_fraction"],
                    "indicconformer_relative_wer_reduction": row[
                        "indicconformer_relative_wer_reduction"
                    ],
                    "paired_wer_delta": delta["macro_wer_delta_a_minus_b"],
                    "paired_wer_delta_ci_lower": delta["bootstrap_95ci"][0],
                    "paired_wer_delta_ci_upper": delta["bootstrap_95ci"][1],
                    "probability_indicconformer_better": delta[
                        "probability_a_has_lower_macro_wer"
                    ],
                }
            )
    print("THREE_MODEL_PAIRED_SUMMARY " + json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
