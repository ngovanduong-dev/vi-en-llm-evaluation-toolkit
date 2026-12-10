# Changelog

All notable changes to this project are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
The project does not yet have a tagged release history.

## [Unreleased]

### Fixed

- `jsonl_validator` reads `id` from the validated Pydantic model rather than the
  raw decoded dictionary, keeping normalized IDs consistent during duplicate checks.
- `ifeval` replaces the `DOTALL` code-fence regex with a linear-time line scanner
  so long responses with unclosed fences cannot trigger regex backtracking.
- `check_python_syntax` and `validate_json_text` handle `ValueError` (null bytes)
  and `RecursionError` as structured invalid results instead of crashing callers.
- AST policy blocks `type`, `object`, `dir`, `memoryview`, `format`, `.format`,
  and `.format_map` outside passive type annotations.
- Sandbox runner restricts `__builtins__`, filters imports to the policy
  allowlist, separates candidate and fixture namespaces, sets POSIX `setrlimit`
  soft caps (`memory_limit_mb=256`), and terminates the child process group on
  timeout.
- Human-readable comparison diagnostics escape characters unsupported by stdout
  instead of raising `UnicodeEncodeError`, including ASCII and CP1252 redirects.

### Added

- Opt-in `--non-empty` flag (`allow_empty=False` in Python) for `vi-en-eval` to
  reject zero-line JSONL files without breaking the default validation contract.
- Vietnamese-oriented `ifeval` options: `word_count_mode` (`unicode_word`,
  `hyphen_preserving`, `whitespace_syllable`), `vietnamese_tone_style`
  (`old`/`new`/`consistent`), `forbid_mixed_script_homoglyphs`, and
  `forbid_zero_width_chars`.
- Deterministic verification and calibration CLI (`vi-en-grade`) covering IFEval
  response constraints, AST-gated Python fixture comparisons, Cohen's/Fleiss'
  kappa, and position-swap bias checks.
- Windows CI job (`windows-latest`, Python 3.12) in the quality workflow.

- An evaluator agreement inspector (`vi-en-compare` and Python API) with strict
  input validation, pair-identity joins, missing-coverage reporting, nominal
  A/B/Tie confusion counts, unweighted Cohen's kappa, separate score differences,
  and opt-in rationales. Includes a synthetic arithmetic example and versioned
  JSON report documentation; existing loaders and rubrics are unchanged.
- PEP 621 package metadata, an editable development extra, and the `vi-en-eval`
  console command.
- Ruff, strict mypy, branch coverage, Bandit, dependency audit, and package build
  quality gates.
- A typed linked technical-dataset loader and the `vi-en-dataset` command with
  deterministic read, transport, schema, duplicate-ID, and integrity diagnostics.
- A synthetic three-case Python review dataset with reviewed executable evidence
  for one-shot iteration, repeated-call state leakage, and stable deduplication.

### Changed

- Shared the integer-arithmetic Cohen's kappa core between `iaa_metrics` and
  `agreement`.
- Protected private and local evaluation material through ignored data and
  artifact directories.
- Migrated production modules from `src.*` imports to the installable
  `vi_en_eval` package and expanded CI across Python 3.11, 3.12, and 3.13.
