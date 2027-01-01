"""Metrics and compatibility guards for multilingual Whisper distillation."""
from __future__ import annotations
import unicodedata
import torch
import torch.nn.functional as F

LANGUAGE_NAMES = {"as_in": "assamese", "bn_in": "bengali", "gu_in": "gujarati", "hi_in": "hindi"}


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", str(text)).lower()
    kept = []
    for ch in text:
        category = unicodedata.category(ch)
        kept.append(ch if ch.isspace() or category[0] in {"L", "M", "N"} else " ")
    return " ".join("".join(kept).split())


def edit_distance(ref: list[str], hyp: list[str]) -> int:
    if len(ref) < len(hyp):
        ref, hyp = hyp, ref
    prev = list(range(len(hyp) + 1))
    for i, a in enumerate(ref, 1):
        cur = [i]
        for j, b in enumerate(hyp, 1):
            cur.append(min(cur[-1] + 1, prev[j] + 1, prev[j - 1] + (a != b)))
        prev = cur
    return prev[-1]


def calculate_metrics(references: list[str], hypotheses: list[str]) -> dict:
    if not references or len(references) != len(hypotheses):
        raise ValueError("references and hypotheses must be non-empty and equally sized")
    refs = [normalize_text(x) for x in references]
    hyps = [normalize_text(x) for x in hypotheses]
    word_edits = sum(edit_distance(a.split(), b.split()) for a, b in zip(refs, hyps))
    char_edits = sum(edit_distance(list(a.replace(" ", "")), list(b.replace(" ", ""))) for a, b in zip(refs, hyps))
    word_count = sum(len(x.split()) for x in refs)
    char_count = sum(len(x.replace(" ", "")) for x in refs)
    return {
        "clips": len(refs),
        "wer": word_edits / max(1, word_count),
        "cer": char_edits / max(1, char_count),
    }


def validate_distillation_compatibility(
    teacher_mel_bins: int,
    student_mel_bins: int,
    teacher_vocab_size: int,
    student_vocab_size: int,
    teacher_token_to_id: dict[str, int],
    student_token_to_id: dict[str, int],
) -> dict:
    """Fail closed unless teacher/student features and every token ID align."""
    if teacher_mel_bins != student_mel_bins:
        raise ValueError(
            f"teacher/student mel-bin mismatch: {teacher_mel_bins} != {student_mel_bins}; "
            "use compatible Whisper frontends or implement explicit feature conversion"
        )
    if teacher_vocab_size != student_vocab_size:
        raise ValueError(
            f"teacher/student model vocabulary mismatch: {teacher_vocab_size} != {student_vocab_size}"
        )
    if len(teacher_token_to_id) != teacher_vocab_size or len(student_token_to_id) != student_vocab_size:
        raise ValueError(
            "tokenizer vocabulary length does not match its model config; check tokenizer/model revisions"
        )
    if teacher_token_to_id != student_token_to_id:
        raise ValueError(
            "teacher/student tokenizer token-to-ID mappings differ; logit KL cannot be aligned safely"
        )
    return {
        "mel_bins": int(student_mel_bins),
        "vocab_size": int(student_vocab_size),
        "tokenizer_mapping_identical": True,
    }


def clamp_whisper_label_tokens(token_ids: list[int], max_target_positions: int = 448) -> list[int]:
    """Bound teacher/student decoder labels and preserve the terminal token (normally EOT).

    Whisper Small/Base expose 448 decoder target positions. Keeping the final
    tokenizer special token means long references still teach the model to stop,
    while the original full transcription remains untouched for evaluation.
    """
    if max_target_positions < 2:
        raise ValueError("max_target_positions must be at least 2")
    tokens = list(token_ids)
    if len(tokens) <= max_target_positions:
        return tokens
    return tokens[: max_target_positions - 1] + [tokens[-1]]


def gradient_accumulation_correction(accumulation_steps: int, window_steps: int) -> float:
    """Rescale a final partial accumulation window to its true mean."""
    if accumulation_steps < 1 or window_steps < 1 or window_steps > accumulation_steps:
        raise ValueError("window_steps must be in [1, accumulation_steps]")
    return accumulation_steps / window_steps


def distillation_loss(
    student_logits: torch.Tensor,
    teacher_logits: torch.Tensor,
    labels: torch.Tensor,
    temperature: float,
) -> torch.Tensor:
    if student_logits.shape != teacher_logits.shape:
        raise ValueError("teacher/student logits must have identical shapes and vocabulary")
    if temperature <= 0:
        raise ValueError("temperature must be positive")
    mask = labels.ne(-100)
    if not bool(mask.any()):
        raise ValueError("batch contains no valid target tokens")
    student_log = F.log_softmax(student_logits.float() / temperature, dim=-1)
    teacher_prob = F.softmax(teacher_logits.float() / temperature, dim=-1)
    per_token = F.kl_div(student_log, teacher_prob, reduction="none").sum(-1)
    return (per_token * mask).sum() / mask.sum() * (temperature ** 2)
