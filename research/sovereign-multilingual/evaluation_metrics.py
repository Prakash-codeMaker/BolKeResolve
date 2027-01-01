"""Evaluation metrics for paired multilingual ASR research.

WER/CER are computed after the project's NFC/lowercase/Unicode-aware
normalization. Both equal-language macro scores and pooled micro scores are
reported. Bootstrap intervals resample utterances within each language.
"""
from __future__ import annotations

import unicodedata
from collections import Counter
from typing import Any

import numpy as np

from core import edit_distance, normalize_text

EXPECTED_SCRIPTS = {
    "as": "BENGALI",
    "bn": "BENGALI",
    "gu": "GUJARATI",
    "hi": "DEVANAGARI",
}


def script_profile(text: str, expected_script: str) -> dict[str, Any]:
    letters = [
        char for char in str(text)
        if unicodedata.category(char).startswith("L")
    ]
    if not letters:
        return {
            "dominant_script": "NONE",
            "expected_script_fraction": 0.0,
            "letter_count": 0,
        }
    scripts = [
        unicodedata.name(char, "UNKNOWN").split(" ", 1)[0]
        for char in letters
    ]
    counts = Counter(scripts)
    return {
        "dominant_script": counts.most_common(1)[0][0],
        "expected_script_fraction": sum(
            unicodedata.name(char, "UNKNOWN").startswith(expected_script)
            for char in letters
        ) / len(letters),
        "letter_count": len(letters),
    }


def utterance_error_counts(reference: str, hypothesis: str) -> dict[str, int | float]:
    ref = normalize_text(reference)
    hyp = normalize_text(hypothesis)
    ref_words, hyp_words = ref.split(), hyp.split()
    ref_chars = list(ref.replace(" ", ""))
    hyp_chars = list(hyp.replace(" ", ""))
    word_edits = edit_distance(ref_words, hyp_words)
    char_edits = edit_distance(ref_chars, hyp_chars)
    word_count = len(ref_words)
    char_count = len(ref_chars)
    return {
        "word_edits": word_edits,
        "reference_words": word_count,
        "char_edits": char_edits,
        "reference_chars": char_count,
        "utterance_wer": word_edits / max(1, word_count),
        "utterance_cer": char_edits / max(1, char_count),
    }


def _ratio(edits: np.ndarray, denominator: np.ndarray, idx: np.ndarray | None = None) -> float:
    if idx is None:
        numerator = int(edits.sum())
        denom = int(denominator.sum())
    else:
        numerator = int(edits[idx].sum())
        denom = int(denominator[idx].sum())
    return numerator / max(1, denom)


def score_predictions(
    predictions: list[dict[str, Any]],
    language_order: list[str],
    *,
    bootstrap_replicates: int = 1000,
    bootstrap_seed: int = 20270101,
) -> dict[str, Any]:
    if not predictions:
        raise ValueError("predictions cannot be empty")
    if bootstrap_replicates < 100:
        raise ValueError("use at least 100 bootstrap replicates")

    by_language: dict[str, list[dict[str, Any]]] = {
        language: [] for language in language_order
    }
    seen: set[tuple[str, str]] = set()
    for row in predictions:
        language = str(row["language"])
        if language not in by_language:
            raise ValueError(f"unknown language code: {language}")
        key = (str(row.get("config", language)), str(row["sample_id"]))
        if key in seen:
            raise ValueError(f"duplicate prediction key: {key}")
        seen.add(key)
        expected_script = EXPECTED_SCRIPTS[language]
        profile = script_profile(row["hypothesis"], expected_script)
        errors = utterance_error_counts(row["reference"], row["hypothesis"])
        row.update(profile)
        row.update(errors)
        row["script_pass"] = profile["expected_script_fraction"] >= 0.95
        row["empty_prediction"] = not normalize_text(row["hypothesis"])
        by_language[language].append(row)

    per_language: dict[str, Any] = {}
    arrays: dict[str, dict[str, np.ndarray]] = {}
    for language in language_order:
        rows = by_language[language]
        if not rows:
            raise ValueError(f"no predictions for language {language}")
        arrays[language] = {
            key: np.asarray([int(row[key]) for row in rows], dtype=np.int64)
            for key in ("word_edits", "reference_words", "char_edits", "reference_chars")
        }
        counts = arrays[language]
        per_language[language] = {
            "clips": len(rows),
            "wer": _ratio(counts["word_edits"], counts["reference_words"]),
            "cer": _ratio(counts["char_edits"], counts["reference_chars"]),
            "expected_script_letter_fraction": float(np.mean([
                row["expected_script_fraction"] for row in rows
            ])),
            "script_pass_rate": float(np.mean([
                row["script_pass"] for row in rows
            ])),
            "empty_prediction_rate": float(np.mean([
                row["empty_prediction"] for row in rows
            ])),
            "dominant_scripts": dict(Counter(
                row["dominant_script"] for row in rows
            )),
        }

    macro_wer = float(np.mean([item["wer"] for item in per_language.values()]))
    macro_cer = float(np.mean([item["cer"] for item in per_language.values()]))
    pooled_word_edits = np.concatenate([
        arrays[language]["word_edits"] for language in language_order
    ])
    pooled_ref_words = np.concatenate([
        arrays[language]["reference_words"] for language in language_order
    ])
    pooled_char_edits = np.concatenate([
        arrays[language]["char_edits"] for language in language_order
    ])
    pooled_ref_chars = np.concatenate([
        arrays[language]["reference_chars"] for language in language_order
    ])
    micro_wer = _ratio(pooled_word_edits, pooled_ref_words)
    micro_cer = _ratio(pooled_char_edits, pooled_ref_chars)

    rng = np.random.default_rng(bootstrap_seed)
    macro_wer_samples = np.empty(bootstrap_replicates, dtype=np.float64)
    micro_wer_samples = np.empty(bootstrap_replicates, dtype=np.float64)
    macro_cer_samples = np.empty(bootstrap_replicates, dtype=np.float64)
    micro_cer_samples = np.empty(bootstrap_replicates, dtype=np.float64)

    for rep in range(bootstrap_replicates):
        language_wer, language_cer = [], []
        total_word_edits = total_ref_words = 0
        total_char_edits = total_ref_chars = 0
        for language in language_order:
            count = len(arrays[language]["word_edits"])
            idx = rng.integers(0, count, size=count)
            word_edits = arrays[language]["word_edits"][idx]
            ref_words = arrays[language]["reference_words"][idx]
            char_edits = arrays[language]["char_edits"][idx]
            ref_chars = arrays[language]["reference_chars"][idx]
            language_wer.append(_ratio(word_edits, ref_words))
            language_cer.append(_ratio(char_edits, ref_chars))
            total_word_edits += int(word_edits.sum())
            total_ref_words += int(ref_words.sum())
            total_char_edits += int(char_edits.sum())
            total_ref_chars += int(ref_chars.sum())
        macro_wer_samples[rep] = np.mean(language_wer)
        macro_cer_samples[rep] = np.mean(language_cer)
        micro_wer_samples[rep] = total_word_edits / max(1, total_ref_words)
        micro_cer_samples[rep] = total_char_edits / max(1, total_ref_chars)

    def ci(samples: np.ndarray) -> list[float]:
        lo, hi = np.quantile(samples, [0.025, 0.975])
        return [float(lo), float(hi)]

    return {
        "clips": len(predictions),
        "language_order": language_order,
        "macro_wer": macro_wer,
        "macro_wer_bootstrap_95ci": ci(macro_wer_samples),
        "macro_cer": macro_cer,
        "macro_cer_bootstrap_95ci": ci(macro_cer_samples),
        "micro_wer": micro_wer,
        "micro_wer_bootstrap_95ci": ci(micro_wer_samples),
        "micro_cer": micro_cer,
        "micro_cer_bootstrap_95ci": ci(micro_cer_samples),
        "macro_expected_script_letter_fraction": float(np.mean([
            item["expected_script_letter_fraction"]
            for item in per_language.values()
        ])),
        "macro_script_pass_rate": float(np.mean([
            item["script_pass_rate"] for item in per_language.values()
        ])),
        "macro_empty_prediction_rate": float(np.mean([
            item["empty_prediction_rate"] for item in per_language.values()
        ])),
        "bootstrap_replicates": bootstrap_replicates,
        "bootstrap_seed": bootstrap_seed,
        "per_language": per_language,
    }


def paired_bootstrap_delta(
    predictions_a: list[dict[str, Any]],
    predictions_b: list[dict[str, Any]],
    language_order: list[str],
    *,
    bootstrap_replicates: int = 2000,
    bootstrap_seed: int = 20270102,
) -> dict[str, Any]:
    """Paired bootstrap for macro WER difference A minus B on identical clips."""
    def index_rows(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
        return {
            (str(row["config"]), str(row["sample_id"])): row
            for row in rows
        }

    a_map, b_map = index_rows(predictions_a), index_rows(predictions_b)
    if set(a_map) != set(b_map):
        missing_a = sorted(set(b_map) - set(a_map))
        missing_b = sorted(set(a_map) - set(b_map))
        raise ValueError(
            f"paired predictions have different clip sets; missing A={missing_a[:5]}, "
            f"missing B={missing_b[:5]}"
        )

    per_language: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    point_deltas = []
    for language in language_order:
        keys = [
            key for key, row in a_map.items()
            if str(row["language"]) == language
        ]
        a_counts = [utterance_error_counts(a_map[key]["reference"], a_map[key]["hypothesis"]) for key in keys]
        b_counts = [utterance_error_counts(b_map[key]["reference"], b_map[key]["hypothesis"]) for key in keys]
        a_edits = np.asarray([row["word_edits"] for row in a_counts], dtype=np.int64)
        a_words = np.asarray([row["reference_words"] for row in a_counts], dtype=np.int64)
        b_edits = np.asarray([row["word_edits"] for row in b_counts], dtype=np.int64)
        b_words = np.asarray([row["reference_words"] for row in b_counts], dtype=np.int64)
        if not keys:
            raise ValueError(f"no paired clips for {language}")
        per_language[language] = (a_edits - b_edits, a_words)
        point_deltas.append(_ratio(a_edits, a_words) - _ratio(b_edits, b_words))

    point_macro_delta = float(np.mean(point_deltas))
    rng = np.random.default_rng(bootstrap_seed)
    samples = np.empty(bootstrap_replicates, dtype=np.float64)
    for rep in range(bootstrap_replicates):
        deltas = []
        for language in language_order:
            delta_edits, ref_words = per_language[language]
            count = len(delta_edits)
            idx = rng.integers(0, count, size=count)
            # Use the same sampled utterance IDs for both systems.
            a_rows = [
                row for row in predictions_a
                if str(row["language"]) == language
            ]
            b_rows = {
                (str(row["config"]), str(row["sample_id"])): row
                for row in predictions_b
            }
            keys = [
                (str(row["config"]), str(row["sample_id"]))
                for row in a_rows
            ]
            a_errors = [
                utterance_error_counts(row["reference"], row["hypothesis"])
                for row in a_rows
            ]
            b_errors = [
                utterance_error_counts(b_rows[key]["reference"], b_rows[key]["hypothesis"])
                for key in keys
            ]
            a_edit_arr = np.asarray([row["word_edits"] for row in a_errors], dtype=np.int64)
            a_word_arr = np.asarray([row["reference_words"] for row in a_errors], dtype=np.int64)
            b_edit_arr = np.asarray([row["word_edits"] for row in b_errors], dtype=np.int64)
            b_word_arr = np.asarray([row["reference_words"] for row in b_errors], dtype=np.int64)
            deltas.append(
                _ratio(a_edit_arr, a_word_arr, idx)
                - _ratio(b_edit_arr, b_word_arr, idx)
            )
        samples[rep] = np.mean(deltas)
    lower, upper = np.quantile(samples, [0.025, 0.975])
    return {
        "macro_wer_delta_a_minus_b": point_macro_delta,
        "bootstrap_95ci": [float(lower), float(upper)],
        "probability_a_has_lower_macro_wer": float(np.mean(samples < 0)),
        "bootstrap_replicates": bootstrap_replicates,
        "bootstrap_seed": bootstrap_seed,
    }
