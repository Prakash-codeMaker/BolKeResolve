import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "research" / "sovereign-multilingual" / "core.py"
SPEC = importlib.util.spec_from_file_location("sovereign_core", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MODULE
SPEC.loader.exec_module(MODULE)


def test_language_mapping_covers_initial_indic_cohort():
    assert MODULE.LANGUAGE_NAMES == {
        "as_in": "assamese",
        "bn_in": "bengali",
        "gu_in": "gujarati",
        "hi_in": "hindi",
    }


def test_normalization_preserves_indic_marks_and_digits():
    text = "ମୋର UPI-ରେ ₹୮୫୦ ଗଲା!"
    normalized = MODULE.normalize_text(text)
    assert "୮୫୦" in normalized
    assert "ମୋର" in normalized
    assert "upi" in normalized
    assert "!" not in normalized


def test_metrics_are_bounded_and_report_clip_count():
    result = MODULE.calculate_metrics(["नमस्ते दुनिया", "বাংলা কথা"], ["नमस्ते दुनिया", "বাংলা কথা"])
    assert result["clips"] == 2
    assert result["wer"] == 0.0
    assert result["cer"] == 0.0


def test_distillation_loss_masks_padding_tokens():
    import torch
    logits = torch.zeros((1, 3, 5), requires_grad=True)
    teacher = torch.zeros((1, 3, 5))
    labels = torch.tensor([[1, 2, -100]])
    loss = MODULE.distillation_loss(logits, teacher, labels, temperature=2.0)
    assert torch.isfinite(loss)
    loss.backward()
    assert logits.grad is not None


def test_distillation_rejects_mismatched_vocab_shapes():
    import torch
    student = torch.zeros((1, 2, 5))
    teacher = torch.zeros((1, 2, 6))
    labels = torch.tensor([[1, 2]])
    try:
        MODULE.distillation_loss(student, teacher, labels, temperature=2.0)
    except ValueError as error:
        assert "identical shapes" in str(error)
    else:
        raise AssertionError("mismatched teacher/student vocabularies must fail")


def test_compatible_whisper_small_and_base_configuration_is_accepted():
    vocab = {"<|startoftranscript|>": 0, "token-a": 1, "token-b": 2}
    result = MODULE.validate_distillation_compatibility(80, 80, 3, 3, vocab, dict(vocab))
    assert result == {
        "mel_bins": 80,
        "vocab_size": 3,
        "tokenizer_mapping_identical": True,
    }


def test_distillation_rejects_different_mel_frontends():
    vocab = {"token-a": 0}
    try:
        MODULE.validate_distillation_compatibility(128, 80, 1, 1, vocab, dict(vocab))
    except ValueError as error:
        assert "mel-bin mismatch" in str(error)
    else:
        raise AssertionError("different mel frontends must be rejected")


def test_distillation_rejects_different_tokenizer_mappings():
    teacher_vocab = {"token-a": 0, "token-b": 1}
    student_vocab = {"token-a": 1, "token-b": 0}
    try:
        MODULE.validate_distillation_compatibility(80, 80, 2, 2, teacher_vocab, student_vocab)
    except ValueError as error:
        assert "token-to-ID mappings differ" in str(error)
    else:
        raise AssertionError("same-sized but differently mapped vocabularies must be rejected")



def test_gradient_accumulation_correction_handles_partial_final_window():
    assert MODULE.gradient_accumulation_correction(4, 4) == 1.0
    assert MODULE.gradient_accumulation_correction(4, 2) == 2.0
    assert MODULE.gradient_accumulation_correction(4, 1) == 4.0


def test_gradient_accumulation_correction_rejects_invalid_window():
    try:
        MODULE.gradient_accumulation_correction(4, 5)
    except ValueError as error:
        assert "window_steps" in str(error)
    else:
        raise AssertionError("oversized accumulation window must fail")



def test_whisper_label_truncation_preserves_terminal_token_and_respects_decoder_limit():
    tokens = list(range(500))
    bounded = MODULE.clamp_whisper_label_tokens(tokens, max_target_positions=448)
    assert len(bounded) == 448
    assert bounded[:-1] == tokens[:447]
    assert bounded[-1] == tokens[-1]


def test_whisper_label_tokens_are_unchanged_when_within_decoder_limit():
    tokens = list(range(120))
    assert MODULE.clamp_whisper_label_tokens(tokens, max_target_positions=448) == tokens


def test_whisper_label_truncation_rejects_impossible_decoder_limit():
    try:
        MODULE.clamp_whisper_label_tokens([1, 2, 3], max_target_positions=1)
    except ValueError as error:
        assert "at least 2" in str(error)
    else:
        raise AssertionError("decoder limit must leave room for a content token and terminal token")



# Load the evaluation helpers against the same project normalization implementation.
METRICS_SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "research"
    / "sovereign-multilingual"
    / "evaluation_metrics.py"
)
sys.modules["core"] = MODULE
METRICS_SPEC = importlib.util.spec_from_file_location("sovereign_evaluation_metrics", METRICS_SCRIPT)
METRICS = importlib.util.module_from_spec(METRICS_SPEC)
sys.modules[METRICS_SPEC.name] = METRICS
METRICS_SPEC.loader.exec_module(METRICS)


def _synthetic_multilingual_predictions(hypothesis_suffix=""):
    examples = []
    script_text = {
        "as": ("অসমীয়া ভাষা", "BENGALI"),
        "bn": ("বাংলা ভাষা", "BENGALI"),
        "gu": ("ગુજરાતી ભાષા", "GUJARATI"),
        "hi": ("हिन्दी भाषा", "DEVANAGARI"),
    }
    for language, (text, _) in script_text.items():
        config = {"as": "as_in", "bn": "bn_in", "gu": "gu_in", "hi": "hi_in"}[language]
        examples.append({
            "language": language,
            "config": config,
            "sample_id": "1",
            "reference": text,
            "hypothesis": text + hypothesis_suffix,
        })
        examples.append({
            "language": language,
            "config": config,
            "sample_id": "2",
            "reference": text,
            "hypothesis": text,
        })
    return examples


def test_evaluation_reports_macro_micro_and_bootstrap_intervals():
    rows = _synthetic_multilingual_predictions(" extra")
    result = METRICS.score_predictions(
        rows, ["as", "bn", "gu", "hi"], bootstrap_replicates=100, bootstrap_seed=7
    )
    assert result["clips"] == 8
    assert result["macro_wer"] > 0
    assert result["micro_wer"] > 0
    assert len(result["macro_wer_bootstrap_95ci"]) == 2
    assert result["macro_wer_bootstrap_95ci"][0] <= result["macro_wer_bootstrap_95ci"][1]
    assert result["macro_script_pass_rate"] == 1.0
    assert result["macro_empty_prediction_rate"] == 0.0
    assert all("utterance_wer" in row for row in rows)


def test_paired_bootstrap_detects_better_system_on_identical_clips():
    better = _synthetic_multilingual_predictions()
    worse = _synthetic_multilingual_predictions(" wrong")
    result = METRICS.paired_bootstrap_delta(
        better,
        worse,
        ["as", "bn", "gu", "hi"],
        bootstrap_replicates=100,
        bootstrap_seed=9,
    )
    assert result["macro_wer_delta_a_minus_b"] < 0
    assert result["bootstrap_95ci"][1] < 0
    assert result["probability_a_has_lower_macro_wer"] > 0.95
