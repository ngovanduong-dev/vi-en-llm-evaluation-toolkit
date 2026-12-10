from __future__ import annotations

import re
import unicodedata
from typing import Literal, Self, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, model_validator

from vi_en_eval._json import decode_json

WordCountMode: TypeAlias = Literal["unicode_word", "whitespace_syllable", "hyphen_preserving"]
VietnameseToneStyle: TypeAlias = Literal["old", "new", "consistent"]


class IFEvalConstraintSpec(BaseModel):
    """Deterministic hard-constraint specification for verifying LLM responses."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    require_unicode_nfc: bool = Field(
        default=True,
        description="Require precomposed Unicode NFC normalization rather than decomposed NFD combining characters.",
    )
    min_words: int | None = Field(default=None, ge=1)
    max_words: int | None = Field(default=None, ge=1)
    exact_bullet_count: int | None = Field(default=None, ge=0)
    forbidden_phrases: tuple[str, ...] = Field(default_factory=tuple)
    required_keywords: tuple[str, ...] = Field(default_factory=tuple)
    require_markdown_table: bool = Field(default=False)
    require_valid_json_block: bool = Field(default=False)
    required_json_keys: tuple[str, ...] = Field(default_factory=tuple)
    word_count_mode: WordCountMode = Field(default="unicode_word")
    vietnamese_tone_style: VietnameseToneStyle | None = Field(default=None)
    forbid_mixed_script_homoglyphs: bool = Field(default=False)
    forbid_zero_width_chars: bool = Field(default=False)

    @model_validator(mode="after")
    def validate_constraints(self) -> Self:
        if self.min_words is not None and self.max_words is not None:
            if self.min_words > self.max_words:
                raise ValueError("min_words must not exceed max_words")
        for values in (self.forbidden_phrases, self.required_keywords, self.required_json_keys):
            if any(not value.strip() for value in values):
                raise ValueError("Constraint terms must not be blank")
        return self


class ConstraintViolation(BaseModel):
    """Detailed record of a single constraint violation with quantitative evidence."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    constraint_name: str
    expected: str
    actual: str
    evidence_rationale: str


class IFEvalVerificationReport(BaseModel):
    """Comprehensive verification report with a synthesized evidence-based English rationale."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    passed: bool
    total_checks: int
    passed_checks: int
    score_ratio: float = Field(ge=0.0, le=1.0)
    word_count: int
    is_unicode_nfc: bool
    violations: tuple[ConstraintViolation, ...]
    synthesized_english_rationale: str


_WORD_PATTERN = re.compile(r"\b\w+\b", flags=re.UNICODE)
_HYPHEN_WORD_PATTERN = re.compile(r"\w+(?:[-']\w+)*", flags=re.UNICODE)
_ALPHA_TOKEN_PATTERN = re.compile(r"[^\W\d_]+", flags=re.UNICODE)
_BULLET_PATTERN = re.compile(r"^[ \t]*(?:[-*+•]|\d+[.)])[ \t]+\S.*$", flags=re.MULTILINE)

# Exclude "qu" so words like "quý" or "quà" are never misclassified as tone-placement variants.
_VI_TONE_ONSETS = frozenset(
    {
        "",
        "b",
        "c",
        "ch",
        "d",
        "đ",
        "g",
        "gh",
        "h",
        "k",
        "kh",
        "l",
        "m",
        "n",
        "ng",
        "ngh",
        "nh",
        "p",
        "ph",
        "r",
        "s",
        "t",
        "th",
        "tr",
        "v",
        "x",
    }
)
_OLD_TONE_RIMES = frozenset(
    {"òa", "óa", "ỏa", "õa", "ọa", "òe", "óe", "ỏe", "õe", "ọe", "ùy", "úy", "ủy", "ũy", "ụy"}
)
_NEW_TONE_RIMES = frozenset(
    {"oà", "oá", "oả", "oã", "oạ", "oè", "oé", "oẻ", "oẽ", "oẹ", "uỳ", "uý", "uỷ", "uỹ", "uỵ"}
)
_ZERO_WIDTH_CHARS = frozenset({"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad"})


def _split_fenced_blocks(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Scan triple-backtick blocks in linear time so unclosed fences cannot stall regexes."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    outside_lines: list[str] = []
    fenced_blocks: list[tuple[str, str]] = []
    in_fence = False
    open_line = ""
    fence_info = ""
    fence_body: list[str] = []

    for line in normalized.split("\n"):
        if not in_fence:
            stripped = line.lstrip(" \t")
            if stripped.startswith("```") and "`" not in stripped[3:]:
                in_fence = True
                open_line = line
                fence_info = stripped[3:].strip()
                fence_body = []
                continue
            outside_lines.append(line)
            continue

        if line.strip() == "```":
            fenced_blocks.append((fence_info, "\n".join(fence_body)))
            # Keep a blank separator so prose/table lines before and after a block cannot merge.
            outside_lines.append("")
            in_fence = False
            open_line = ""
            fence_info = ""
            fence_body = []
            continue

        fence_body.append(line)

    if in_fence:
        outside_lines.append(open_line)
        outside_lines.extend(fence_body)

    return "\n".join(outside_lines), fenced_blocks


def _count_words(text: str, mode: WordCountMode) -> int:
    if mode == "unicode_word":
        return len(_WORD_PATTERN.findall(text))
    if mode == "hyphen_preserving":
        return len(_HYPHEN_WORD_PATTERN.findall(text))
    return sum(1 for token in text.split() if any(ch.isalnum() for ch in token))


def _find_vietnamese_tone_styles(text: str) -> tuple[list[str], list[str]]:
    old_tokens: list[str] = []
    new_tokens: list[str] = []
    for token in _ALPHA_TOKEN_PATTERN.findall(text):
        lower = token.casefold()
        if len(lower) < 2:
            continue
        onset, rime = lower[:-2], lower[-2:]
        if onset not in _VI_TONE_ONSETS:
            continue
        if rime in _OLD_TONE_RIMES:
            old_tokens.append(token)
        elif rime in _NEW_TONE_RIMES:
            new_tokens.append(token)
    return old_tokens, new_tokens


def _script_family(ch: str) -> str | None:
    if unicodedata.category(ch).startswith("M"):
        return None
    name = unicodedata.name(ch, "")
    for prefix in ("LATIN", "CYRILLIC", "GREEK"):
        if name.startswith(f"{prefix} "):
            return prefix
    return None


def _find_mixed_script_tokens(text: str) -> list[str]:
    mixed: list[str] = []
    for token in _ALPHA_TOKEN_PATTERN.findall(text):
        scripts = {family for ch in token if (family := _script_family(ch)) is not None}
        if "LATIN" in scripts and ("CYRILLIC" in scripts or "GREEK" in scripts):
            mixed.append(token)
    return mixed


def _has_markdown_table(text: str) -> bool:
    lines = text.splitlines()
    for index, line in enumerate(lines[1:], start=1):
        cells = [
            cell.strip() for cell in line.strip().removeprefix("|").removesuffix("|").split("|")
        ]
        header = lines[index - 1].strip().removeprefix("|").removesuffix("|").split("|")
        if (
            "|" in line
            and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells)
            and len(header) == len(cells)
            and all(cell.strip() for cell in header)
        ):
            return True
    return False


def _normalize_nfc_lower(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def verify_instruction_following(
    response_text: str,
    spec: IFEvalConstraintSpec,
) -> IFEvalVerificationReport:
    """Verify deterministic formatting and lexical constraints and synthesize an English evaluation rationale."""
    violations: list[ConstraintViolation] = []
    total_checks = 0

    is_nfc = unicodedata.is_normalized("NFC", response_text)
    if spec.require_unicode_nfc:
        total_checks += 1
        if not is_nfc:
            violations.append(
                ConstraintViolation(
                    constraint_name="unicode_nfc_normalization",
                    expected="Strictly NFC-normalized Vietnamese text",
                    actual="Text differs from its NFC normalization",
                    evidence_rationale=(
                        "The response is not Unicode NFC-normalized; NFD sequences are one "
                        "possible cause."
                    ),
                )
            )

    nfc_text = unicodedata.normalize("NFC", response_text).replace("\r\n", "\n").replace("\r", "\n")
    nfc_lower = nfc_text.casefold()
    prose_nfc, _ = _split_fenced_blocks(nfc_text)
    word_count = _count_words(nfc_text, spec.word_count_mode)

    if spec.min_words is not None:
        total_checks += 1
        if word_count < spec.min_words:
            violations.append(
                ConstraintViolation(
                    constraint_name="min_words",
                    expected=f">= {spec.min_words} words",
                    actual=f"{word_count} words",
                    evidence_rationale=(
                        f"Failed minimum length constraint: expected at least {spec.min_words} "
                        f"words, but the response contains only {word_count} words."
                    ),
                )
            )

    if spec.max_words is not None:
        total_checks += 1
        if word_count > spec.max_words:
            violations.append(
                ConstraintViolation(
                    constraint_name="max_words",
                    expected=f"<= {spec.max_words} words",
                    actual=f"{word_count} words",
                    evidence_rationale=(
                        f"Exceeded maximum length constraint: expected at most {spec.max_words} "
                        f"words, but the response contains {word_count} words."
                    ),
                )
            )

    if spec.exact_bullet_count is not None:
        total_checks += 1
        bullets = _BULLET_PATTERN.findall(prose_nfc)
        if len(bullets) != spec.exact_bullet_count:
            violations.append(
                ConstraintViolation(
                    constraint_name="exact_bullet_count",
                    expected=f"Exactly {spec.exact_bullet_count} bullet items",
                    actual=f"{len(bullets)} bullet items",
                    evidence_rationale=(
                        f"Failed formatting constraint: requested exactly {spec.exact_bullet_count} "
                        f"bullet points, but found {len(bullets)}."
                    ),
                )
            )

    if spec.forbidden_phrases:
        total_checks += 1
        found_forbidden = [
            phrase
            for phrase in spec.forbidden_phrases
            if _normalize_nfc_lower(phrase) and _normalize_nfc_lower(phrase) in nfc_lower
        ]
        if found_forbidden:
            joined = ", ".join(f"'{p}'" for p in found_forbidden)
            violations.append(
                ConstraintViolation(
                    constraint_name="forbidden_phrases",
                    expected="0 forbidden terms",
                    actual=f"Found: {joined}",
                    evidence_rationale=(
                        f"Violated negative constraint by including forbidden phrase(s): {joined}."
                    ),
                )
            )

    if spec.required_keywords:
        total_checks += 1
        missing_keywords = [
            kw
            for kw in spec.required_keywords
            if _normalize_nfc_lower(kw) and _normalize_nfc_lower(kw) not in nfc_lower
        ]
        if missing_keywords:
            joined = ", ".join(f"'{k}'" for k in missing_keywords)
            violations.append(
                ConstraintViolation(
                    constraint_name="required_keywords",
                    expected=f"Must include all required keywords: {list(spec.required_keywords)}",
                    actual=f"Missing: {joined}",
                    evidence_rationale=(
                        f"Omitted required keyword(s) specified in the prompt: {joined}."
                    ),
                )
            )

    if spec.require_markdown_table:
        total_checks += 1
        if not _has_markdown_table(prose_nfc):
            violations.append(
                ConstraintViolation(
                    constraint_name="require_markdown_table",
                    expected="Valid Markdown table with header separator row",
                    actual="No valid Markdown table found",
                    evidence_rationale=(
                        "Failed formatting constraint: the response does not contain a valid "
                        "Markdown table."
                    ),
                )
            )

    if spec.require_valid_json_block or spec.required_json_keys:
        total_checks += 1
        # Decode original text so normalization cannot silently change JSON keys.
        _, raw_blocks = _split_fenced_blocks(response_text)
        candidates = [body for info, body in raw_blocks if info.casefold() in {"", "json"}]
        raw_json_candidate = candidates[0] if candidates else response_text.strip()
        try:
            if len(candidates) > 1:
                raise ValueError("Multiple JSON blocks are ambiguous")
            parsed_json = decode_json(raw_json_candidate)
            if spec.required_json_keys:
                if not isinstance(parsed_json, dict):
                    violations.append(
                        ConstraintViolation(
                            constraint_name="required_json_keys",
                            expected="JSON object (dict) containing required keys",
                            actual=f"JSON root is {type(parsed_json).__name__}",
                            evidence_rationale=(
                                "Expected a JSON object with specific keys, but the output JSON "
                                "root is not an object."
                            ),
                        )
                    )
                else:
                    missing_keys = [k for k in spec.required_json_keys if k not in parsed_json]
                    if missing_keys:
                        violations.append(
                            ConstraintViolation(
                                constraint_name="required_json_keys",
                                expected=f"Keys present: {list(spec.required_json_keys)}",
                                actual=f"Missing keys: {missing_keys}",
                                evidence_rationale=(
                                    f"The JSON payload is missing required key(s): {missing_keys}."
                                ),
                            )
                        )
        except (ValueError, RecursionError) as exc:
            violations.append(
                ConstraintViolation(
                    constraint_name="require_valid_json_block",
                    expected="Syntactically valid JSON payload",
                    actual=type(exc).__name__,
                    evidence_rationale=(f"The JSON payload failed decoding or selection: {exc}."),
                )
            )

    if spec.vietnamese_tone_style is not None:
        total_checks += 1
        old_tokens, new_tokens = _find_vietnamese_tone_styles(prose_nfc)
        old_sample = ", ".join(dict.fromkeys(old_tokens))
        new_sample = ", ".join(dict.fromkeys(new_tokens))
        if spec.vietnamese_tone_style == "consistent" and old_tokens and new_tokens:
            violations.append(
                ConstraintViolation(
                    constraint_name="vietnamese_tone_style",
                    expected="Consistent Vietnamese tone placement (old or new style)",
                    actual=f"Mixed old ({old_sample}) and new ({new_sample})",
                    evidence_rationale=(
                        f"Mixed old-style ({old_sample}) and new-style ({new_sample}) "
                        "Vietnamese tone placement in the same response."
                    ),
                )
            )
        elif spec.vietnamese_tone_style == "old" and new_tokens:
            violations.append(
                ConstraintViolation(
                    constraint_name="vietnamese_tone_style",
                    expected="Old-style Vietnamese tone placement (e.g., hòa, thủy)",
                    actual=f"New-style token(s): {new_sample}",
                    evidence_rationale=(
                        f"Expected old-style Vietnamese tone placement, but found: {new_sample}."
                    ),
                )
            )
        elif spec.vietnamese_tone_style == "new" and old_tokens:
            violations.append(
                ConstraintViolation(
                    constraint_name="vietnamese_tone_style",
                    expected="New-style Vietnamese tone placement (e.g., hoà, thuỷ)",
                    actual=f"Old-style token(s): {old_sample}",
                    evidence_rationale=(
                        f"Expected new-style Vietnamese tone placement, but found: {old_sample}."
                    ),
                )
            )

    if spec.forbid_mixed_script_homoglyphs:
        total_checks += 1
        mixed_tokens = _find_mixed_script_tokens(prose_nfc)
        if mixed_tokens:
            sample = ", ".join(dict.fromkeys(mixed_tokens))
            violations.append(
                ConstraintViolation(
                    constraint_name="mixed_script_homoglyphs",
                    expected="Single-script words without mixed Latin/Cyrillic/Greek characters",
                    actual=f"Mixed-script token(s): {sample}",
                    evidence_rationale=(
                        f"Detected mixed-script homoglyph character(s) in token(s): {sample}."
                    ),
                )
            )

    if spec.forbid_zero_width_chars:
        total_checks += 1
        found_zw = [ch for ch in response_text if ch in _ZERO_WIDTH_CHARS]
        if found_zw:
            codes = ", ".join(f"U+{ord(ch):04X}" for ch in sorted(set(found_zw)))
            violations.append(
                ConstraintViolation(
                    constraint_name="zero_width_chars",
                    expected="No zero-width or soft-hyphen invisible characters",
                    actual=f"{len(found_zw)} char(s): {codes}",
                    evidence_rationale=(
                        f"Found {len(found_zw)} invisible formatting character(s): {codes}."
                    ),
                )
            )

    passed_checks = max(0, total_checks - len(violations))
    score_ratio = round(passed_checks / total_checks, 4) if total_checks > 0 else 1.0
    passed = len(violations) == 0

    if passed:
        rationale = (
            f"The response followed all {total_checks} deterministic instruction constraints "
            f"(word count: {word_count}, Unicode NFC valid: {is_nfc})."
        )
    else:
        bullet_reasons = " ".join(v.evidence_rationale for v in violations)
        rationale = (
            f"The response failed {len(violations)} out of {total_checks} deterministic "
            f"instruction constraints. {bullet_reasons}"
        )

    return IFEvalVerificationReport(
        passed=passed,
        total_checks=total_checks,
        passed_checks=passed_checks,
        score_ratio=score_ratio,
        word_count=word_count,
        is_unicode_nfc=is_nfc,
        violations=tuple(violations),
        synthesized_english_rationale=rationale,
    )
