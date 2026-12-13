#!/usr/bin/env python3
"""Extended 120-clip Hinglish ASR benchmark.

Uses Trelis/CoSHE-500 eval only (CC-BY-NC-4.0; non-commercial evaluation).
No audio from this benchmark is used for training. The original 24 pilot
transcripts are excluded where transcript identifiers match. Two Whisper
checkpoints are compared on identical clean and deterministic noisy clips.
"""
from __future__ import annotations

import argparse
import csv
import gc
import hashlib
import io
import json
import math
import os
import random
import re
import statistics
import time
import unicodedata
from collections import defaultdict
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from datasets import Audio, load_dataset
from indic_transliteration import sanscript
from indic_transliteration.sanscript import transliterate
from jiwer import cer, wer
from scipy.signal import butter, sosfilt
from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

SAMPLE_RATE = 16_000
PILOT_SEED = 42
EXTENDED_SEED = 2026
PILOT_SIZE = 24

MODELS = [
    {
        "name": "whisper-base-hinglish",
        "model_id": "abhishekgautamm/whisper-base-hinglish",
        "processor_id": "abhishekgautamm/whisper-base-hinglish",
        "language": "en",
        "license_note": "MIT model-card tag; underlying training-data rights need separate verification",
    },
    {
        "name": "whisper-base-general",
        "model_id": "openai/whisper-base",
        "processor_id": "openai/whisper-base",
        "language": "en",
        "license_note": "Apache-2.0",
    },
]


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=120)
    p.add_argument("--max-new-tokens", type=int, default=256)
    p.add_argument("--snr-db", type=float, default=20.0)
    p.add_argument("--output-dir", default="outputs/shopvoice-hinglish-extended-120")
    return p.parse_args()


def transcript_key(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    return " ".join(re.findall(r"[\w]+", text, flags=re.UNICODE))


def script_mix(text: str) -> str:
    deva = 0
    latin = 0
    for token in text.split():
        has_deva = any("\u0900" <= ch <= "\u097F" for ch in token)
        has_latin = any(("a" <= ch.lower() <= "z") for ch in token)
        if has_deva:
            deva += 1
        elif has_latin:
            latin += 1
    total = deva + latin
    if total == 0:
        return "other"
    ratio = deva / total
    if ratio >= 0.65:
        return "devanagari-heavy"
    if ratio <= 0.35:
        return "latin-heavy"
    return "mixed-script"


def duration_bucket(seconds: float) -> str:
    if seconds < 5.0:
        return "short-under-5s"
    if seconds < 10.0:
        return "medium-5-to-10s"
    return "long-10s-plus"


def decode_row(row):
    audio = row.get("audio")
    text = (row.get("transcription") or "").strip()
    if not audio or not text:
        return None
    payload = audio.get("bytes")
    path = audio.get("path")
    if payload is not None:
        x, rate = sf.read(io.BytesIO(payload), dtype="float32")
    elif path:
        x, rate = sf.read(path, dtype="float32")
    else:
        return None
    if x.ndim == 2:
        x = x.mean(axis=1)
    if rate != SAMPLE_RATE:
        factor = math.gcd(int(rate), SAMPLE_RATE)
        from scipy.signal import resample_poly
        x = resample_poly(x, SAMPLE_RATE // factor, int(rate) // factor).astype(np.float32)
    if x.ndim != 1 or len(x) < SAMPLE_RATE // 2:
        return None
    x = np.asarray(x, dtype=np.float32)
    duration = len(x) / SAMPLE_RATE
    speaker = None
    for name in ("speaker_id", "speaker", "client_id", "speakerid"):
        value = row.get(name)
        if value is not None and isinstance(value, (str, int)):
            speaker = str(value)
            break
    return {
        "audio": x,
        "text": text,
        "duration_seconds": duration,
        "script_mix": script_mix(text),
        "duration_bucket": duration_bucket(duration),
        "speaker_key": speaker,
        "clip_key": hashlib.sha1(transcript_key(text).encode("utf-8")).hexdigest()[:16],
    }


def get_pilot_keys() -> set[str]:
    ds = load_dataset("Trelis/CoSHE-500", split="eval", streaming=True)
    ds = ds.shuffle(seed=PILOT_SEED, buffer_size=500)
    ds = ds.cast_column("audio", Audio(decode=False))
    keys = set()
    for row in ds:
        text = (row.get("transcription") or "").strip()
        audio = row.get("audio")
        if not audio or not text:
            continue
        # The original pilot's loader also discarded clips below 0.5 seconds
        # and required a decodable file. Reproduce those filters for exclusion.
        item = decode_row(row)
        if item is None:
            continue
        keys.add(transcript_key(text))
        if len(keys) >= PILOT_SIZE:
            break
    return keys


def load_extended_sample(limit: int):
    print("REBUILDING_PILOT_EXCLUSION_KEYS", flush=True)
    excluded = get_pilot_keys()
    print(f"PILOT_KEYS={len(excluded)}", flush=True)

    ds = load_dataset("Trelis/CoSHE-500", split="eval", streaming=True)
    ds = ds.shuffle(seed=EXTENDED_SEED, buffer_size=500)
    ds = ds.cast_column("audio", Audio(decode=False))
    candidates = []
    seen = set()
    dataset_fields = None
    for row in ds:
        if dataset_fields is None:
            dataset_fields = sorted(row.keys())
            print("DATASET_FIELDS " + json.dumps(dataset_fields), flush=True)
        text = (row.get("transcription") or "").strip()
        if not text:
            continue
        key = transcript_key(text)
        if key in excluded or key in seen:
            continue
        item = decode_row(row)
        if item is None:
            continue
        seen.add(key)
        candidates.append(item)

    if len(candidates) < limit:
        raise RuntimeError(f"Only {len(candidates)} non-pilot clips available; requested {limit}")

    buckets = defaultdict(list)
    for item in candidates:
        buckets[(item["script_mix"], item["duration_bucket"])].append(item)

    # Allocate the requested sample proportionally across script-mix x duration
    # strata, then correct rounding without exceeding bucket capacities.
    total = len(candidates)
    exact = {k: limit * len(v) / total for k, v in buckets.items()}
    quotas = {k: min(len(buckets[k]), int(math.floor(exact[k]))) for k in buckets}
    remaining = limit - sum(quotas.values())
    for key in sorted(buckets, key=lambda k: (exact[k] - math.floor(exact[k])), reverse=True):
        if remaining <= 0:
            break
        if quotas[key] < len(buckets[key]):
            quotas[key] += 1
            remaining -= 1
    if remaining:
        for key in buckets:
            take = min(remaining, len(buckets[key]) - quotas[key])
            quotas[key] += take
            remaining -= take
            if remaining <= 0:
                break

    rng = random.Random(EXTENDED_SEED)
    selected = []
    stratum_stats = {}
    for key, items in buckets.items():
        rng.shuffle(items)
        quota = quotas[key]
        selected.extend(items[:quota])
        stratum_stats[f"{key[0]}|{key[1]}"] = {
            "available_after_pilot_exclusion": len(items),
            "selected": quota,
        }
    rng.shuffle(selected)
    if len(selected) != limit:
        raise RuntimeError(f"Stratified sampler produced {len(selected)} clips, expected {limit}")

    speaker_ids = [x["speaker_key"] for x in selected if x["speaker_key"] is not None]
    distinct_speakers = len(set(speaker_ids)) if speaker_ids else None
    meta = {
        "dataset": "Trelis/CoSHE-500 eval",
        "license": "CC-BY-NC-4.0; non-commercial evaluation only",
        "pilot_exclusion": {
            "prior_pilot_size": PILOT_SIZE,
            "unique_transcript_keys_rebuilt": len(excluded),
            "sampling_seed_original": PILOT_SEED,
            "sampling_seed_extended": EXTENDED_SEED,
            "dedupe_key": "normalized transcription text; audio IDs not exposed by current streaming wrapper",
        },
        "selected_clips": len(selected),
        "available_nonpilot_clips": len(candidates),
        "strata": stratum_stats,
        "speaker_metadata_field_available": bool(speaker_ids),
        "distinct_speakers_in_sample": distinct_speakers,
        "speaker_note": "No speaker-level balancing is claimed unless a speaker field is available in the dataset rows.",
        "clips": [
            {
                "clip_key": x["clip_key"],
                "duration_seconds": round(x["duration_seconds"], 3),
                "script_mix": x["script_mix"],
                "duration_bucket": x["duration_bucket"],
            }
            for x in selected
        ],
    }
    return selected, meta


def noisy_copy(audio: np.ndarray, snr_db: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    x = np.asarray(audio, dtype=np.float32).copy()
    rms = float(np.sqrt(np.mean(x * x) + 1e-9))
    noise_rms = rms / (10.0 ** (snr_db / 20.0))
    x += rng.normal(0.0, noise_rms, size=x.shape).astype(np.float32)
    sos = butter(2, [120.0, 6500.0], btype="bandpass", fs=SAMPLE_RATE, output="sos")
    x = sosfilt(sos, x).astype(np.float32)
    return np.clip(x, -1.0, 1.0)


def romanize_devanagari(text: str) -> str:
    return transliterate(text, sanscript.DEVANAGARI, sanscript.ITRANS)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFC", romanize_devanagari(text)).lower()
    kept = []
    for ch in text:
        category = unicodedata.category(ch)
        if ch.isspace() or category[0] in {"L", "M", "N"}:
            kept.append(ch)
        else:
            kept.append(" ")
    return " ".join("".join(kept).split())


def classify_ref_token(token: str) -> str:
    deva = any("\u0900" <= ch <= "\u097F" for ch in token)
    latin = any(("a" <= ch.lower() <= "z") for ch in token)
    if deva and latin:
        return "mixed"
    if deva:
        return "devanagari"
    if latin:
        return "latin"
    return "other"


def align_script_errors(reference: str, hypothesis: str):
    """Levenshtein alignment; substitutions/deletions assigned by reference script."""
    ref_tokens = []
    for raw in reference.split():
        label = classify_ref_token(raw)
        parts = normalize(raw).split()
        ref_tokens.extend((part, label) for part in parts)
    hyp_tokens = normalize(hypothesis).split()
    a = [x[0] for x in ref_tokens]
    labels = [x[1] for x in ref_tokens]
    n, m = len(a), len(hyp_tokens)
    dp = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        dp[i][0] = i
    for j in range(m + 1):
        dp[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            sub = dp[i - 1][j - 1] + (a[i - 1] != hyp_tokens[j - 1])
            dp[i][j] = min(sub, dp[i - 1][j] + 1, dp[i][j - 1] + 1)

    counts = {k: {"reference_words": 0, "substitutions": 0, "deletions": 0} for k in ("devanagari", "latin", "mixed", "other")}
    for label in labels:
        counts[label]["reference_words"] += 1
    insertions = 0
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and a[i - 1] == hyp_tokens[j - 1] and dp[i][j] == dp[i - 1][j - 1]:
            i -= 1
            j -= 1
        elif i > 0 and j > 0 and dp[i][j] == dp[i - 1][j - 1] + 1:
            counts[labels[i - 1]]["substitutions"] += 1
            i -= 1
            j -= 1
        elif i > 0 and dp[i][j] == dp[i - 1][j] + 1:
            counts[labels[i - 1]]["deletions"] += 1
            i -= 1
        else:
            insertions += 1
            j -= 1
    return counts, insertions


def entity_like_tokens(text: str):
    """Conservative proxy: numbers and mid-utterance capitalized Latin tokens."""
    words = text.split()
    found = []
    for idx, word in enumerate(words):
        clean = re.sub(r"^[^\w]+|[^\w]+$", "", word)
        if not clean:
            continue
        is_number = any(ch.isdigit() for ch in clean)
        is_capitalized_latin = (
            idx > 0 and len(clean) > 1 and clean[0].isupper()
            and any("A" <= ch <= "Z" for ch in clean)
        )
        if is_number or is_capitalized_latin:
            norm = normalize(clean)
            if norm:
                found.append(norm)
    return found


def evaluate_model(config, rows, args, out):
    print(f"LOADING_MODEL {config['name']}", flush=True)
    processor = AutoProcessor.from_pretrained(config["processor_id"])
    model = AutoModelForSpeechSeq2Seq.from_pretrained(config["model_id"]).eval().to("cpu")
    model.generation_config.language = config["language"]
    model.generation_config.task = "transcribe"
    model.generation_config.forced_decoder_ids = None

    per_condition = []
    all_predictions = []
    for condition in ("clean", "noisy"):
        references, predictions = [], []
        repetitions = []
        latencies = []
        durations = []
        mix_refs = defaultdict(list)
        mix_hyps = defaultdict(list)
        duration_refs = defaultdict(list)
        duration_hyps = defaultdict(list)
        entity_total = 0
        entity_hits = 0
        entity_clips = 0
        script_counts = {k: {"reference_words": 0, "substitutions": 0, "deletions": 0} for k in ("devanagari", "latin", "mixed", "other")}
        total_insertions = 0

        for index, row in enumerate(rows):
            audio = row["audio"] if condition == "clean" else noisy_copy(
                row["audio"], args.snr_db, EXTENDED_SEED + index
            )
            inputs = processor.feature_extractor(
                audio, sampling_rate=SAMPLE_RATE, return_tensors="pt"
            )
            started = time.perf_counter()
            with torch.inference_mode():
                ids = model.generate(
                    input_features=inputs.input_features,
                    max_new_tokens=args.max_new_tokens,
                    num_beams=1,
                    language=config["language"],
                    task="transcribe",
                    no_repeat_ngram_size=3,
                    repetition_penalty=1.1,
                )
            latency = time.perf_counter() - started
            pred = processor.tokenizer.batch_decode(ids, skip_special_tokens=True)[0].strip()
            ref_norm, pred_norm = normalize(row["text"]), normalize(pred)
            references.append(ref_norm)
            predictions.append(pred_norm)
            latencies.append(latency)
            durations.append(row["duration_seconds"])
            repetitions.append(repeated_trigram_fraction(pred_norm))
            mix_refs[row["script_mix"]].append(ref_norm)
            mix_hyps[row["script_mix"]].append(pred_norm)
            duration_refs[row["duration_bucket"]].append(ref_norm)
            duration_hyps[row["duration_bucket"]].append(pred_norm)

            counts, insertions = align_script_errors(row["text"], pred)
            total_insertions += insertions
            for key, val in counts.items():
                for metric, value in val.items():
                    script_counts[key][metric] += value

            entities = entity_like_tokens(row["text"])
            if entities:
                entity_clips += 1
                pred_set = set(pred_norm.split())
                entity_total += len(entities)
                entity_hits += sum(token in pred_set for token in entities)

            all_predictions.append({
                "clip_key": row["clip_key"],
                "model": config["name"],
                "condition": condition,
                "duration_seconds": round(row["duration_seconds"], 3),
                "script_mix": row["script_mix"],
                "duration_bucket": row["duration_bucket"],
                "reference": row["text"],
                "prediction": pred,
                "reference_romanized_itrans": ref_norm,
                "prediction_romanized_itrans": pred_norm,
                "entity_like_tokens_reference": " | ".join(entities),
                "entity_like_tokens_recalled": " | ".join([x for x in entities if x in set(pred_norm.split())]),
                "inference_seconds": round(latency, 4),
            })
            print(f"{config['name']} {condition}: {index + 1}/{len(rows)}", flush=True)

        grouped_mix = {}
        for key in sorted(mix_refs):
            grouped_mix[key] = {
                "clips": len(mix_refs[key]),
                "wer_romanized_itrans": float(wer(mix_refs[key], mix_hyps[key])),
                "cer_romanized_itrans": float(cer(mix_refs[key], mix_hyps[key])),
            }
        grouped_duration = {}
        for key in sorted(duration_refs):
            grouped_duration[key] = {
                "clips": len(duration_refs[key]),
                "wer_romanized_itrans": float(wer(duration_refs[key], duration_hyps[key])),
                "cer_romanized_itrans": float(cer(duration_refs[key], duration_hyps[key])),
            }
        script_rates = {}
        for key, val in script_counts.items():
            denom = val["reference_words"]
            if denom:
                script_rates[key] = {
                    **val,
                    "substitution_deletion_rate_excluding_insertions": (
                        val["substitutions"] + val["deletions"]
                    ) / denom,
                }
        total_audio_seconds = sum(durations)
        total_inference_seconds = sum(latencies)
        metrics = {
            "model": config["name"],
            "model_id": config["model_id"],
            "model_license_note": config["license_note"],
            "condition": condition,
            "clips": len(references),
            "wer_romanized_itrans": float(wer(references, predictions)),
            "cer_romanized_itrans": float(cer(references, predictions)),
            "by_reference_script_mix": grouped_mix,
            "by_duration": grouped_duration,
            "by_reference_script_token": script_rates,
            "insertions_total": total_insertions,
            "entity_like_token_recall_proxy": (entity_hits / entity_total) if entity_total else None,
            "entity_like_reference_tokens": entity_total,
            "clips_with_entity_like_tokens": entity_clips,
            "entity_proxy_note": "Heuristic only: numeric tokens and mid-utterance capitalized Latin tokens; not a validated named-entity benchmark.",
            "mean_repeated_trigram_fraction": float(np.mean(repetitions)),
            "latency_seconds_per_clip_median": float(statistics.median(latencies)),
            "latency_seconds_per_clip_p95": float(np.percentile(latencies, 95)),
            "total_inference_seconds": round(total_inference_seconds, 3),
            "real_time_factor": round(total_inference_seconds / max(total_audio_seconds, 1e-9), 3),
            "snr_db": args.snr_db if condition == "noisy" else None,
            "normalizer": "NFC + Devanagari-to-ITRANS; lower-case; punctuation removed; letters/marks/digits retained",
            "caution": "The ITRANS score is not the LIPI normalization used by some publisher benchmarks.",
        }
        target = out / f"{config['name']}_{condition}_metrics.json"
        target.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
        per_condition.append(metrics)
        print("METRICS " + json.dumps(metrics, ensure_ascii=False), flush=True)

    del model, processor
    gc.collect()
    return per_condition, all_predictions


def repeated_trigram_fraction(text: str) -> float:
    tokens = text.split()
    grams = [tuple(tokens[i:i + 3]) for i in range(max(0, len(tokens) - 2))]
    if not grams:
        return 0.0
    return (len(grams) - len(set(grams))) / len(grams)


def main():
    args = parse_args()
    if args.limit < 100 or args.limit > 200 or args.max_new_tokens < 1 or args.snr_db <= 0:
        raise SystemExit("limit must be 100–200; token ceiling and SNR must be positive")
    random.seed(EXTENDED_SEED)
    np.random.seed(EXTENDED_SEED)
    torch.manual_seed(EXTENDED_SEED)
    torch.set_num_threads(min(4, os.cpu_count() or 1))
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)

    print("LOADING_NEW_STRATIFIED_COSHE_SAMPLE", flush=True)
    rows, sample_meta = load_extended_sample(args.limit)
    (out / "sample_composition.json").write_text(
        json.dumps(sample_meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("SAMPLE_COMPOSITION " + json.dumps({
        "selected_clips": len(rows),
        "strata": sample_meta["strata"],
        "distinct_speakers": sample_meta["distinct_speakers_in_sample"],
        "speaker_metadata_available": sample_meta["speaker_metadata_field_available"],
    }, ensure_ascii=False), flush=True)

    all_metrics = []
    all_predictions = []
    for config in MODELS:
        metrics, predictions = evaluate_model(config, rows, args, out)
        all_metrics.extend(metrics)
        all_predictions.extend(predictions)

    with (out / "all_predictions.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(all_predictions[0].keys()))
        writer.writeheader()
        writer.writerows(all_predictions)

    summary = {
        "experiment": "shopvoice-hinglish-extended-model-selection",
        "dataset": "Trelis/CoSHE-500 eval",
        "license": "CC-BY-NC-4.0; non-commercial evaluation only",
        "clips": len(rows),
        "pilot_clips_excluded_by_transcript_key": PILOT_SIZE,
        "models": [m["name"] for m in MODELS],
        "conditions": ["clean", "noisy"],
        "noise_snr_db": args.snr_db,
        "training": "none; CoSHE is evaluation-only",
        "sample_selection": "stratified by transcript script-mix and clip duration; transcript-key exclusion of the 24-clip pilot",
        "scoring": "ITRANS-transliterated corpus WER/CER, not LIPI; grouped script and duration metrics",
        "latency": "CPU wall-clock model.generate time; excludes preprocessing/model loading",
        "entity_measure": "heuristic numeric/proper-case token recall proxy, not verified named entity accuracy",
        "speaker_note": "speaker-stratified sampling is only possible if the dataset exposes a speaker field; see sample_composition.json",
    }
    (out / "comparison_summary.json").write_text(
        json.dumps({"summary": summary, "metrics": all_metrics}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print("FINAL_SUMMARY " + json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
