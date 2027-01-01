#!/usr/bin/env python3
"""Compare Whisper's language/task generation kwargs with explicit decoder prompts.

This is a generation-only diagnostic. It does not train, write model weights, or
use the held-out FLEURS test split.
"""
from __future__ import annotations

import csv
import json
import sys
import unicodedata
from pathlib import Path

import numpy as np
import torch
from transformers import WhisperForConditionalGeneration, WhisperProcessor

from core import LANGUAGE_NAMES, calculate_metrics
from train_distill import load_split

LANGUAGE_SCRIPT = {
    "hi_in": "DEVANAGARI",
    "bn_in": "BENGALI",
    "as_in": "BENGALI",  # Assamese is represented in the Bengali-Assamese script block.
    "gu_in": "GUJARATI",
}
LANGUAGE_SHORT = {
    "hi_in": "hi",
    "bn_in": "bn",
    "as_in": "as",
    "gu_in": "gu",
}
LANGUAGES = ["hi_in", "bn_in", "as_in", "gu_in"]
SEED = 20270101
SAMPLES_PER_LANGUAGE = 3
MAX_NEW_TOKENS = 384


def dominant_script(text: str) -> str:
    counts: dict[str, int] = {}
    for char in text:
        if not char.isalpha():
            continue
        name = unicodedata.name(char, "UNKNOWN").split(" ", 1)[0]
        counts[name] = counts.get(name, 0) + 1
    return max(counts, key=counts.get) if counts else "NONE"


def script_fraction(text: str, expected: str) -> float:
    letters = [
        char for char in text
        if char.isalpha() and unicodedata.category(char).startswith("L")
    ]
    if not letters:
        return 0.0
    matched = sum(
        unicodedata.name(char, "UNKNOWN").startswith(expected)
        for char in letters
    )
    return matched / len(letters)


def run_generation(model, processor, rows, method: str, device):
    model.eval()
    predictions = []
    for row in rows:
        language_name = LANGUAGE_NAMES[row["language"]]
        language_code = LANGUAGE_SHORT[row["language"]]
        processor.tokenizer.set_prefix_tokens(
            language=language_name, task="transcribe"
        )
        features = torch.tensor(
            row["features"], dtype=torch.float32, device=device
        ).unsqueeze(0)

        with torch.inference_mode():
            if method == "language_task_kwargs":
                generated = model.generate(
                    input_features=features,
                    language=language_name,
                    task="transcribe",
                    num_beams=1,
                    max_new_tokens=MAX_NEW_TOKENS,
                    no_repeat_ngram_size=3,
                )
            elif method == "explicit_decoder_prompt":
                prompt_ids = processor.tokenizer.get_decoder_prompt_ids(
                    language=language_name,
                    task="transcribe",
                    no_timestamps=True,
                )
                expected_language_token = processor.tokenizer.convert_tokens_to_ids(
                    f"<|{language_code}|>"
                )
                prompt_language_ids = [
                    token_id for position, token_id in prompt_ids if position == 1
                ]
                if prompt_language_ids != [expected_language_token]:
                    raise RuntimeError(
                        f"{row['language']} prompt mismatch: "
                        f"{prompt_language_ids} != {[expected_language_token]}"
                    )
                generated = model.generate(
                    input_features=features,
                    forced_decoder_ids=prompt_ids,
                    num_beams=1,
                    max_new_tokens=MAX_NEW_TOKENS,
                    no_repeat_ngram_size=3,
                )
            else:
                raise ValueError(f"unknown generation method: {method}")

        hypothesis = processor.tokenizer.batch_decode(
            generated, skip_special_tokens=True
        )[0].strip()
        sequence_tokens = int(generated.shape[-1])
        predictions.append({
            "language": row["language"],
            "reference": row["reference"],
            "hypothesis": hypothesis,
            "dominant_script": dominant_script(hypothesis),
            "expected_script_fraction": script_fraction(
                hypothesis, LANGUAGE_SCRIPT[row["language"]]
            ),
            "decoder_sequence_tokens": sequence_tokens,
            "near_token_cap": sequence_tokens >= MAX_NEW_TOKENS + 1,
        })
    return predictions


def summarize(predictions, model_name, method):
    per_language = {}
    for lang in LANGUAGES:
        items = [x for x in predictions if x["language"] == lang]
        metrics = calculate_metrics(
            [x["reference"] for x in items],
            [x["hypothesis"] for x in items],
        )
        per_language[lang] = {
            **metrics,
            "expected_script_fraction": float(np.mean(
                [x["expected_script_fraction"] for x in items]
            )),
            "dominant_scripts": [x["dominant_script"] for x in items],
            "near_token_cap_fraction": float(np.mean(
                [x["near_token_cap"] for x in items]
            )),
            "mean_decoder_sequence_tokens": float(np.mean(
                [x["decoder_sequence_tokens"] for x in items]
            )),
        }
    return {
        "model": model_name,
        "method": method,
        "clips": len(predictions),
        "macro_wer": float(np.mean([x["wer"] for x in per_language.values()])),
        "macro_cer": float(np.mean([x["cer"] for x in per_language.values()])),
        "macro_expected_script_fraction": float(np.mean([
            x["expected_script_fraction"] for x in per_language.values()
        ])),
        "macro_near_token_cap_fraction": float(np.mean([
            x["near_token_cap_fraction"] for x in per_language.values()
        ])),
        "per_language": per_language,
    }


def main():
    torch.set_num_threads(2)
    device = torch.device("cpu")
    out = Path("outputs/sovereign-generation-diagnostic")
    out.mkdir(parents=True, exist_ok=True)

    processor = WhisperProcessor.from_pretrained("openai/whisper-base")
    rows = []
    prompt_manifest = {}
    for index, language in enumerate(LANGUAGES):
        name = LANGUAGE_NAMES[language]
        code = LANGUAGE_SHORT[language]
        processor.tokenizer.set_prefix_tokens(language=name, task="transcribe")
        prompt_ids = processor.tokenizer.get_decoder_prompt_ids(
            language=name, task="transcribe", no_timestamps=True
        )
        language_id = processor.tokenizer.convert_tokens_to_ids(f"<|{code}|>")
        prompt_manifest[language] = {
            "language_name": name,
            "language_token": f"<|{code}|>",
            "language_token_id": int(language_id),
            "decoder_prompt_ids": [[int(p), int(t)] for p, t in prompt_ids],
            "expected_script": LANGUAGE_SCRIPT[language],
        }
        rows.extend(load_split(
            language,
            "validation",
            SAMPLES_PER_LANGUAGE,
            SEED + 100 + index,
            processor,
        ))

    results = []
    for model_name in ["openai/whisper-small", "openai/whisper-base"]:
        model = WhisperForConditionalGeneration.from_pretrained(
            model_name, torch_dtype=torch.float32, low_cpu_mem_usage=True
        ).to(device).eval()
        # The two diagnostic paths must each control the decoder prefix themselves.
        if getattr(model, "generation_config", None) is not None:
            model.generation_config.forced_decoder_ids = None
        if hasattr(model.config, "forced_decoder_ids"):
            model.config.forced_decoder_ids = None

        short_name = model_name.rsplit("/", 1)[-1]
        for method in ["language_task_kwargs", "explicit_decoder_prompt"]:
            predictions = run_generation(
                model, processor, rows, method, device
            )
            summary = summarize(predictions, model_name, method)
            results.append(summary)
            with (out / f"{short_name}_{method}_predictions.csv").open(
                "w", encoding="utf-8", newline=""
            ) as handle:
                writer = csv.DictWriter(
                    handle,
                    fieldnames=[
                        "language", "reference", "hypothesis",
                        "dominant_script", "expected_script_fraction",
                        "decoder_sequence_tokens", "near_token_cap",
                    ],
                )
                writer.writeheader()
                writer.writerows(predictions)
            print("DIAGNOSTIC " + json.dumps(summary, ensure_ascii=False), flush=True)
        del model

    payload = {
        "status": "completed",
        "dataset": "google/fleurs",
        "split": "validation",
        "clips_per_language": SAMPLES_PER_LANGUAGE,
        "total_clips": len(rows),
        "max_new_tokens": MAX_NEW_TOKENS,
        "prompt_manifest": prompt_manifest,
        "results": results,
        "note": (
            "Generation-only diagnostic; no training. The FLEURS validation subset "
            "is used to test decoder prompt behavior and the 384-token decode cap. "
            "It is not a final benchmark."
        ),
    }
    (out / "generation_diagnostic.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("FINAL_DIAGNOSTIC " + json.dumps(payload, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
