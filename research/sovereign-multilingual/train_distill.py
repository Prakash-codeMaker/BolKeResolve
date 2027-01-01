#!/usr/bin/env python3
"""FLEURS multilingual ASR teacher/student distillation pilot."""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import random
import shutil
import time
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from datasets import Audio, load_dataset
from peft import LoraConfig, PeftModel, get_peft_model
from scipy.signal import resample_poly
from transformers import WhisperConfig, WhisperForConditionalGeneration, WhisperProcessor

from core import (
    LANGUAGE_NAMES,
    calculate_metrics,
    clamp_whisper_label_tokens,
    distillation_loss,
    gradient_accumulation_correction,
    validate_distillation_compatibility,
)

SR = 16000
DATASET = "google/fleurs"


def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--languages", default="hi_in,bn_in,as_in,gu_in")
    # Whisper Small and Base share the 80-bin frontend and multilingual tokenizer.
    p.add_argument("--teacher-model", default="openai/whisper-small")
    p.add_argument("--student-model", default="openai/whisper-base")
    p.add_argument("--train-per-language", type=int, default=1500)
    p.add_argument("--validation-per-language", type=int, default=128)
    p.add_argument("--test-per-language", type=int, default=128)
    p.add_argument("--max-steps", type=int, default=1500)
    p.add_argument("--batch-size", type=int, default=2)
    p.add_argument("--gradient-accumulation", type=int, default=4)
    p.add_argument("--checkpoint-every-steps", type=int, default=100,
                   help="save a resumable checkpoint every N optimizer-aligned micro-steps")
    p.add_argument("--resume-from", default=None,
                   help="resume from a checkpoint directory created under the output directory")
    p.add_argument("--learning-rate", type=float, default=1e-4)
    p.add_argument("--temperature", type=float, default=2.0)
    p.add_argument("--ce-weight", type=float, default=0.5)
    p.add_argument("--lora-r", type=int, default=16)
    p.add_argument("--max-new-tokens", type=int, default=128)
    p.add_argument("--min-validation-wer-improvement", type=float, default=0.0)
    p.add_argument("--max-language-wer-regression", type=float, default=0.02)
    p.add_argument("--seed", type=int, default=20270101)
    p.add_argument("--output-dir", default="outputs/sovereign-multilingual-pilot")
    p.add_argument("--smoke", action="store_true")
    p.add_argument("--cpu-calibration", action="store_true",
                   help="run a small four-language Whisper Small-to-Base CPU calibration")
    p.add_argument("--cpu-calibration-steps", type=int, default=32,
                   help="training micro-steps for the bounded CPU calibration")
    p.add_argument("--cpu-calibration-train-per-language", type=int, default=16)
    p.add_argument("--cpu-calibration-validation-per-language", type=int, default=3)
    p.add_argument("--cpu-calibration-test-per-language", type=int, default=3)
    p.add_argument("--cpu-calibration-max-new-tokens", type=int, default=128)
    p.add_argument("--cpu-calibration-output-dir", default="outputs/sovereign-multilingual-cpu-calibration-v2")
    p.add_argument("--smoke-steps", type=int, default=1,
                   help="number of tiny optimizer steps when --smoke is enabled")
    p.add_argument("--check-model-compatibility", action="store_true",
                    help="check teacher/student configs and tokenizer IDs without downloading model weights")
    a = p.parse_args()
    if a.smoke and a.cpu_calibration:
        p.error("--smoke and --cpu-calibration cannot be used together")
    if a.cpu_calibration:
        if min(
            a.cpu_calibration_steps,
            a.cpu_calibration_train_per_language,
            a.cpu_calibration_validation_per_language,
            a.cpu_calibration_test_per_language,
            a.cpu_calibration_max_new_tokens,
        ) < 1:
            p.error("CPU calibration step, sample counts and decode length must be positive")
        a.languages = "hi_in,bn_in,as_in,gu_in"
        a.teacher_model = "openai/whisper-small"
        a.student_model = "openai/whisper-base"
        a.train_per_language = a.cpu_calibration_train_per_language
        a.validation_per_language = a.cpu_calibration_validation_per_language
        a.test_per_language = a.cpu_calibration_test_per_language
        a.max_steps, a.batch_size, a.gradient_accumulation = (
            a.cpu_calibration_steps, 1, 2
        )
        a.output_dir = a.cpu_calibration_output_dir
        a.max_new_tokens = a.cpu_calibration_max_new_tokens
    if a.smoke:
        if a.smoke_steps < 1:
            p.error("--smoke-steps must be positive")
        a.languages = "hi_in,bn_in"
        a.teacher_model = a.student_model = "openai/whisper-tiny"
        a.train_per_language, a.validation_per_language, a.test_per_language = 4, 2, 2
        a.max_steps, a.batch_size, a.gradient_accumulation = a.smoke_steps, 1, 2
        a.output_dir = "outputs/sovereign-multilingual-smoke"
        a.max_new_tokens = 48
    a.languages = [x.strip() for x in a.languages.split(",") if x.strip()]
    if len(a.languages) < 2 or set(a.languages) - set(LANGUAGE_NAMES):
        p.error(f"languages must be selected from: {', '.join(sorted(LANGUAGE_NAMES))}")
    for key in (
        "train_per_language",
        "validation_per_language",
        "test_per_language",
        "max_steps",
        "batch_size",
        "gradient_accumulation",
        "lora_r",
    ):
        if getattr(a, key) < 1:
            p.error(f"--{key.replace('_', '-')} must be positive")
    if a.learning_rate <= 0 or a.temperature <= 0 or not 0 < a.ce_weight <= 1:
        p.error("learning rate and temperature must be positive; CE weight must be in (0,1]")
    if a.min_validation_wer_improvement < 0 or a.max_language_wer_regression < 0:
        p.error("validation WER gate thresholds must be non-negative")
    if a.checkpoint_every_steps < 1:
        p.error("--checkpoint-every-steps must be positive")
    if a.checkpoint_every_steps % a.gradient_accumulation != 0:
        p.error("--checkpoint-every-steps must be divisible by --gradient-accumulation")
    return a



def check_model_compatibility(teacher_model, student_model):
    """Check configs, processor frontends and token IDs without loading model weights."""
    teacher_config = WhisperConfig.from_pretrained(teacher_model)
    student_config = WhisperConfig.from_pretrained(student_model)
    teacher_processor = WhisperProcessor.from_pretrained(teacher_model)
    student_processor = WhisperProcessor.from_pretrained(student_model)
    result = validate_distillation_compatibility(
        teacher_mel_bins=teacher_config.num_mel_bins,
        student_mel_bins=student_config.num_mel_bins,
        teacher_vocab_size=teacher_config.vocab_size,
        student_vocab_size=student_config.vocab_size,
        teacher_token_to_id=teacher_processor.tokenizer.get_vocab(),
        student_token_to_id=student_processor.tokenizer.get_vocab(),
    )
    teacher_features = teacher_processor.feature_extractor.feature_size
    student_features = student_processor.feature_extractor.feature_size
    if teacher_features != student_features:
        raise RuntimeError(
            f"teacher/student processor feature sizes differ: {teacher_features} != {student_features}"
        )
    if student_features != student_config.num_mel_bins:
        raise RuntimeError(
            "student processor feature size does not match the student model mel-bin config"
        )
    result.update({
        "teacher_model": teacher_model,
        "student_model": student_model,
        "processor_feature_size": int(student_features),
    })
    return result


def decode_audio(row):
    audio = row.get("audio") or {}
    payload, path = audio.get("bytes"), audio.get("path")
    if payload is not None:
        wav, rate = sf.read(io.BytesIO(payload), dtype="float32")
    elif path:
        wav, rate = sf.read(path, dtype="float32")
    else:
        return None
    if wav.ndim == 2:
        wav = wav.mean(axis=1)
    if int(rate) != SR:
        divisor = math.gcd(int(rate), SR)
        wav = resample_poly(wav, SR // divisor, int(rate) // divisor).astype(np.float32)
    if wav.ndim != 1 or wav.size < SR // 2:
        return None
    return np.clip(wav[: SR * 30], -1.0, 1.0).astype(np.float32)


def load_split(config, split, limit, seed, processor):
    ds = load_dataset(DATASET, config, split=split, streaming=True)
    ds = ds.shuffle(seed=seed, buffer_size=max(128, min(1024, limit)))
    ds = ds.cast_column("audio", Audio(decode=False))
    rows, tokenizer = [], processor.tokenizer
    tokenizer.set_prefix_tokens(language=LANGUAGE_NAMES[config], task="transcribe")
    for item in ds:
        text = (item.get("transcription") or "").strip()
        wav = decode_audio(item)
        if not text or wav is None:
            continue
        features = processor.feature_extractor(
            wav,
            sampling_rate=SR,
            padding="max_length",
            truncation=True,
            max_length=SR * 30,
            return_tensors="np",
        ).input_features[0]
        labels = tokenizer(text).input_ids
        if labels and labels[0] == tokenizer.bos_token_id:
            labels = labels[1:]
        # Keep full text in `reference` for evaluation, but cap decoder targets
        # to Whisper's 448 positions and retain the terminal token (EOT).
        labels = clamp_whisper_label_tokens(labels, max_target_positions=448)
        if labels:
            rows.append(
                {
                    "language": config,
                    "reference": text,
                    "features": np.asarray(features, dtype=np.float16),
                    "labels": labels,
                }
            )
        if len(rows) >= limit:
            break
    if len(rows) != limit:
        raise RuntimeError(f"{config}/{split}: wanted {limit} valid clips, got {len(rows)}")
    return rows


def collate(rows, device):
    features = torch.tensor(
        np.stack([row["features"] for row in rows]), dtype=torch.float32, device=device
    )
    width = max(len(row["labels"]) for row in rows)
    labels = torch.full((len(rows), width), -100, dtype=torch.long, device=device)
    for index, row in enumerate(rows):
        labels[index, : len(row["labels"])] = torch.tensor(row["labels"], device=device)
    return features, labels


def autocast(device, dtype):
    if device.type == "cuda":
        return torch.autocast(device_type="cuda", dtype=dtype)
    return torch.autocast(device_type="cpu", enabled=False)


def configure_generation(model):
    # Language/task are passed explicitly at generation time; clear legacy defaults.
    if getattr(model, "generation_config", None) is not None:
        model.generation_config.forced_decoder_ids = None


def evaluate(model, rows, processor, device, dtype, label, out, max_tokens):
    model.eval()
    references, hypotheses, predictions = [], [], []
    for row in rows:
        processor.tokenizer.set_prefix_tokens(
            language=LANGUAGE_NAMES[row["language"]], task="transcribe"
        )
        features = torch.tensor(
            row["features"], dtype=torch.float32, device=device
        ).unsqueeze(0)
        with torch.inference_mode(), autocast(device, dtype):
            ids = model.generate(
                input_features=features,
                language=LANGUAGE_NAMES[row["language"]],
                task="transcribe",
                num_beams=1,
                max_new_tokens=max_tokens,
                no_repeat_ngram_size=3,
            )
        hypothesis = processor.tokenizer.batch_decode(ids, skip_special_tokens=True)[0].strip()
        references.append(row["reference"])
        hypotheses.append(hypothesis)
        predictions.append(
            {
                "language": row["language"],
                "reference": row["reference"],
                "hypothesis": hypothesis,
            }
        )
    by_language = {}
    for language in sorted({row["language"] for row in rows}):
        indices = [i for i, row in enumerate(rows) if row["language"] == language]
        by_language[language] = calculate_metrics(
            [references[i] for i in indices], [hypotheses[i] for i in indices]
        )
    metrics = {
        "label": label,
        "macro_wer": float(np.mean([item["wer"] for item in by_language.values()])),
        "macro_cer": float(np.mean([item["cer"] for item in by_language.values()])),
        "pooled": calculate_metrics(references, hypotheses),
        "per_language": by_language,
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{label}_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with (out / f"{label}_predictions.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=["language", "reference", "hypothesis"]
        )
        writer.writeheader()
        writer.writerows(predictions)
    print("METRICS " + json.dumps(metrics, ensure_ascii=False), flush=True)
    return metrics


def validation_gate(before, after, min_improvement, max_language_regression):
    """Promotion check uses validation only; the held-out test set never controls the gate."""
    macro_improvement = before["macro_wer"] - after["macro_wer"]
    language_deltas = {
        language: after["per_language"][language]["wer"] - before["per_language"][language]["wer"]
        for language in sorted(before["per_language"])
    }
    regressions = {
        language: delta
        for language, delta in language_deltas.items()
        if delta > max_language_regression
    }
    passed = macro_improvement > min_improvement and not regressions
    reasons = []
    if macro_improvement <= min_improvement:
        reasons.append(
            "macro validation WER improvement did not exceed the configured minimum"
        )
    if regressions:
        reasons.append("one or more languages exceeded the allowed validation WER regression")
    return {
        "passed": bool(passed),
        "macro_wer_improvement_absolute": float(macro_improvement),
        "minimum_macro_wer_improvement_absolute": float(min_improvement),
        "max_per_language_wer_regression_absolute": float(max_language_regression),
        "per_language_wer_delta_after_minus_before": {
            language: float(delta) for language, delta in language_deltas.items()
        },
        "languages_over_regression_limit": regressions,
        "reasons": reasons,
        "test_set_used_for_gate": False,
    }


def _checkpoint_run_config(args):
    return {
        "teacher_model": args.teacher_model,
        "student_model": args.student_model,
        "languages": list(args.languages),
        "train_per_language": args.train_per_language,
        "validation_per_language": args.validation_per_language,
        "test_per_language": args.test_per_language,
        "batch_size": args.batch_size,
        "gradient_accumulation": args.gradient_accumulation,
        "learning_rate": args.learning_rate,
        "temperature": args.temperature,
        "ce_weight": args.ce_weight,
        "lora_r": args.lora_r,
        "seed": args.seed,
        "max_new_tokens": args.max_new_tokens,
    }


def save_training_checkpoint(student, optimizer, scaler, step, history, rng, args, out):
    checkpoint_root = out / "checkpoints"
    checkpoint_root.mkdir(parents=True, exist_ok=True)
    checkpoint = checkpoint_root / f"step-{step:06d}"
    staging = checkpoint_root / f".step-{step:06d}.tmp"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    student.save_pretrained(staging / "adapter", safe_serialization=True)
    state = {
        "step": int(step),
        "run_config": _checkpoint_run_config(args),
        "optimizer_state": optimizer.state_dict(),
        "scaler_state": scaler.state_dict(),
        "history": history,
        "sampling_rng_state": rng.getstate(),
        "python_rng_state": random.getstate(),
        "numpy_rng_state": np.random.get_state(),
        "torch_rng_state": torch.get_rng_state(),
        "cuda_rng_state": torch.cuda.get_rng_state_all() if torch.cuda.is_available() else None,
    }
    torch.save(state, staging / "trainer_state.pt")
    if checkpoint.exists():
        shutil.rmtree(checkpoint)
    staging.replace(checkpoint)
    (checkpoint_root / "latest_checkpoint.txt").write_text(
        checkpoint.name + "\n", encoding="utf-8"
    )
    print(f"CHECKPOINT {checkpoint} step={step}", flush=True)


def load_baseline_metrics(out):
    names = (
        "teacher_validation",
        "student_before_validation",
        "teacher_test_baseline",
        "student_before_test",
    )
    metrics = {}
    for name in names:
        path = out / f"{name}_metrics.json"
        if not path.exists():
            raise RuntimeError(
                f"cannot resume: required baseline metrics are missing: {path}"
            )
        metrics[name] = json.loads(path.read_text(encoding="utf-8"))
    return metrics


def train(teacher, student, train_rows, processor, args, device, dtype, out, resume_from=None):
    teacher.eval()
    student.train()
    parameters = [parameter for parameter in student.parameters() if parameter.requires_grad]
    if not parameters:
        raise RuntimeError("No trainable LoRA parameters found")
    optimizer = torch.optim.AdamW(parameters, lr=args.learning_rate, weight_decay=0.01)
    scaler = torch.amp.GradScaler(
        "cuda", enabled=(device.type == "cuda" and dtype == torch.float16)
    )
    rng = random.Random(args.seed)
    history = []
    start_step = 0
    if resume_from:
        state_path = Path(resume_from) / "trainer_state.pt"
        if not state_path.is_file():
            raise RuntimeError(f"resume state not found: {state_path}")
        # Checkpoints are local artifacts created by this trainer; optimizer/RNG state
        # requires Python object deserialization, so only load trusted own-run files.
        state = torch.load(state_path, map_location="cpu", weights_only=False)
        if state.get("run_config") != _checkpoint_run_config(args):
            raise RuntimeError(
                "checkpoint configuration does not match this run; keep model, data, "
                "language, optimizer and LoRA settings identical when resuming"
            )
        start_step = int(state["step"])
        if start_step >= args.max_steps:
            raise RuntimeError(
                f"checkpoint is already at step {start_step}; max-steps must be larger"
            )
        optimizer.load_state_dict(state["optimizer_state"])
        scaler.load_state_dict(state.get("scaler_state", {}))
        history = list(state.get("history", []))
        rng.setstate(state["sampling_rng_state"])
        random.setstate(state["python_rng_state"])
        np.random.set_state(state["numpy_rng_state"])
        torch.set_rng_state(state["torch_rng_state"])
        if device.type == "cuda" and state.get("cuda_rng_state") is not None:
            torch.cuda.set_rng_state_all(state["cuda_rng_state"])
        print(f"RESUME step={start_step} checkpoint={resume_from}", flush=True)

    optimizer.zero_grad(set_to_none=True)
    # Every saved checkpoint follows an optimizer update. Restart the next
    # accumulation window from zero, including after a final partial window.
    steps_in_accumulation_window = 0
    for step in range(start_step + 1, args.max_steps + 1):
        batch = [train_rows[rng.randrange(len(train_rows))] for _ in range(args.batch_size)]
        features, labels = collate(batch, device)
        for row in batch:
            processor.tokenizer.set_prefix_tokens(
                language=LANGUAGE_NAMES[row["language"]], task="transcribe"
            )
        with torch.no_grad(), autocast(device, dtype):
            teacher_logits = teacher(input_features=features, labels=labels).logits
        with autocast(device, dtype):
            student_output = student(input_features=features, labels=labels)
            kl = distillation_loss(
                student_output.logits, teacher_logits, labels, args.temperature
            )
            loss = args.ce_weight * student_output.loss + (1.0 - args.ce_weight) * kl
            scaled_loss = loss / args.gradient_accumulation
        if scaler.is_enabled():
            scaler.scale(scaled_loss).backward()
        else:
            scaled_loss.backward()
        steps_in_accumulation_window += 1

        optimizer_step = (
            steps_in_accumulation_window == args.gradient_accumulation
            or step == args.max_steps
        )
        if optimizer_step:
            if scaler.is_enabled():
                scaler.unscale_(optimizer)
            # Correct the final partial accumulation window to its true mean.
            if steps_in_accumulation_window < args.gradient_accumulation:
                correction = gradient_accumulation_correction(
                    args.gradient_accumulation, steps_in_accumulation_window
                )
                for parameter in parameters:
                    if parameter.grad is not None:
                        parameter.grad.mul_(correction)
            torch.nn.utils.clip_grad_norm_(parameters, 1.0)
            if scaler.is_enabled():
                scaler.step(optimizer)
                scaler.update()
            else:
                optimizer.step()
            optimizer.zero_grad(set_to_none=True)
            steps_in_accumulation_window = 0

        item = {
            "step": step,
            "loss": float(loss.detach().cpu()),
            "ce": float(student_output.loss.detach().cpu()),
            "kl": float(kl.detach().cpu()),
        }
        history.append(item)
        if step == 1 or step % 25 == 0 or step == args.max_steps:
            print("TRAIN " + json.dumps(item), flush=True)
        if optimizer_step and (
            (step - start_step) % args.checkpoint_every_steps == 0 or step == args.max_steps
        ):
            save_training_checkpoint(
                student, optimizer, scaler, step, history, rng, args, out
            )
    return history


def main():
    args = parse_args()
    if args.check_model_compatibility:
        compatibility = check_model_compatibility(args.teacher_model, args.student_model)
        print("DISTILLATION_COMPATIBILITY " + json.dumps(compatibility), flush=True)
        return
    random.seed(args.seed)
    np.random.seed(args.seed)
    torch.manual_seed(args.seed)
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    if torch.cuda.is_available():
        device = torch.device("cuda")
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    else:
        device, dtype = torch.device("cpu"), torch.float32
    if device.type != "cuda" and not (args.smoke or args.cpu_calibration):
        raise RuntimeError(
            "Full training requires CUDA; use --smoke for plumbing tests or "
            "--cpu-calibration for the bounded four-language CPU experiment."
        )
    print(
        "ENV "
        + json.dumps(
            {"device": str(device), "dtype": str(dtype), "languages": args.languages},
            ensure_ascii=False,
        ),
        flush=True,
    )

    processor = WhisperProcessor.from_pretrained(args.student_model)
    teacher_processor = WhisperProcessor.from_pretrained(args.teacher_model)
    data = {"train": [], "validation": [], "test": []}
    for index, language in enumerate(args.languages):
        data["train"] += load_split(
            language, "train", args.train_per_language, args.seed + index, processor
        )
        data["validation"] += load_split(
            language, "validation", args.validation_per_language,
            args.seed + 100 + index, processor
        )
        data["test"] += load_split(
            language, "test", args.test_per_language,
            args.seed + 200 + index, processor
        )
        print(
            f"DATA {language}: train={args.train_per_language} "
            f"validation={args.validation_per_language} test={args.test_per_language}",
            flush=True,
        )

    teacher = WhisperForConditionalGeneration.from_pretrained(
        args.teacher_model, torch_dtype=dtype, low_cpu_mem_usage=True
    ).to(device).eval()
    base = WhisperForConditionalGeneration.from_pretrained(
        args.student_model, torch_dtype=dtype, low_cpu_mem_usage=True
    ).to(device)
    compatibility = validate_distillation_compatibility(
        teacher_mel_bins=teacher.config.num_mel_bins,
        student_mel_bins=base.config.num_mel_bins,
        teacher_vocab_size=teacher.config.vocab_size,
        student_vocab_size=base.config.vocab_size,
        teacher_token_to_id=teacher_processor.tokenizer.get_vocab(),
        student_token_to_id=processor.tokenizer.get_vocab(),
    )
    if teacher_processor.feature_extractor.feature_size != processor.feature_extractor.feature_size:
        raise RuntimeError(
            "teacher/student processor feature sizes differ despite model config validation"
        )
    if processor.feature_extractor.feature_size != base.config.num_mel_bins:
        raise RuntimeError(
            "student processor feature size does not match the student model mel-bin config"
        )
    print("DISTILLATION_COMPATIBILITY " + json.dumps(compatibility), flush=True)
    del teacher_processor
    configure_generation(teacher)
    configure_generation(base)

    base.config.use_cache = False
    if args.resume_from:
        resume_path = Path(args.resume_from)
        if not resume_path.is_dir():
            raise RuntimeError(f"resume checkpoint directory does not exist: {resume_path}")
        student = PeftModel.from_pretrained(
            base, resume_path / "adapter", is_trainable=True
        ).to(device)
    else:
        student = get_peft_model(
            base,
            LoraConfig(
                r=args.lora_r,
                lora_alpha=2 * args.lora_r,
                lora_dropout=0.05,
                target_modules=["q_proj", "v_proj"],
                bias="none",
            ),
        ).to(device)
    student.print_trainable_parameters()

    # Baseline files are reused on resume so a checkpoint is compared with the
    # exact same pre-training model and split, not with its already-adapted weights.
    if args.resume_from:
        baselines = load_baseline_metrics(out)
        teacher_val = baselines["teacher_validation"]
        student_before_val = baselines["student_before_validation"]
        teacher_test = baselines["teacher_test_baseline"]
        student_before_test = baselines["student_before_test"]
    else:
        teacher_val = evaluate(
            teacher, data["validation"], processor, device, dtype,
            "teacher_validation", out, args.max_new_tokens
        )
        student_before_val = evaluate(
            student, data["validation"], processor, device, dtype,
            "student_before_validation", out, args.max_new_tokens
        )
        teacher_test = evaluate(
            teacher, data["test"], processor, device, dtype,
            "teacher_test_baseline", out, args.max_new_tokens
        )
        student_before_test = evaluate(
            student, data["test"], processor, device, dtype,
            "student_before_test", out, args.max_new_tokens
        )

    started = time.time()
    history = train(
        teacher, student, data["train"], processor, args, device, dtype,
        out, resume_from=args.resume_from
    )
    student.eval()
    student_after_val = evaluate(
        student, data["validation"], processor, device, dtype,
        "student_after_validation", out, args.max_new_tokens
    )
    gate = validation_gate(
        student_before_val,
        student_after_val,
        args.min_validation_wer_improvement,
        args.max_language_wer_regression,
    )
    student_after_test = evaluate(
        student, data["test"], processor, device, dtype,
        "student_after_test", out, args.max_new_tokens
    )

    student.save_pretrained(out / "adapter", safe_serialization=True)
    processor.save_pretrained(out / "adapter")
    merged = student.merge_and_unload()
    merged.save_pretrained(out / "merged_model", safe_serialization=True)
    processor.save_pretrained(out / "merged_model")
    (out / "training_history.json").write_text(
        json.dumps(history, indent=2), encoding="utf-8"
    )

    summary = {
        "status": "completed",
        "release_gate_passed": gate["passed"],
        "languages": args.languages,
        "dataset": DATASET,
        "dataset_license": "CC-BY-4.0",
        "teacher": args.teacher_model,
        "student_base": args.student_model,
        "compatibility": compatibility,
        "training_steps": args.max_steps,
        "device": str(device),
        "training_seconds": round(time.time() - started, 2),
        "teacher_validation": teacher_val,
        "student_before_validation": student_before_val,
        "student_after_validation": student_after_val,
        "validation_gate": gate,
        "teacher_test_baseline": teacher_test,
        "student_before_test": student_before_test,
        "student_after_test": student_after_test,
        "test_comparisons": {
            "adapted_student_minus_base_student_macro_wer": (
                student_after_test["macro_wer"] - student_before_test["macro_wer"]
            ),
            "base_student_minus_teacher_macro_wer": (
                student_before_test["macro_wer"] - teacher_test["macro_wer"]
            ),
        },
        "note": (
            "Pilot only; FLEURS is read speech, not conversational robustness or all-language "
            "readiness. The validation gate never reads the held-out test metrics."
        ),
    }
    (out / "run_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("FINAL_SUMMARY " + json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
