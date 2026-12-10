"""JSONL validation utilities for synthetic LLM evaluation datasets."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from vi_en_eval._json import JsonPolicyError, decode_json
from vi_en_eval.schemas import SCHEMA_REGISTRY


@dataclass(frozen=True)
class ValidationIssue:
    """A validation problem found in a JSONL file."""

    line_number: int
    code: str
    message: str
    field: str | None = None


@dataclass(frozen=True)
class JsonlValidationResult:
    """Summary returned by the JSONL validator."""

    file_path: str
    schema_name: str
    total_lines: int
    valid_records: int
    issues: list[ValidationIssue]

    @property
    def is_valid(self) -> bool:
        """Return whether validation completed without any issues."""

        return not self.issues

    def to_dict(self) -> dict[str, Any]:
        """Serialize the result for machine-readable CLI output."""

        return {
            "file_path": self.file_path,
            "schema_name": self.schema_name,
            "total_lines": self.total_lines,
            "valid_records": self.valid_records,
            "is_valid": self.is_valid,
            "issues": [asdict(issue) for issue in self.issues],
        }


_ModelT = TypeVar("_ModelT", bound=BaseModel)


@dataclass(frozen=True)
class _TypedJsonlValidationResult(Generic[_ModelT]):
    """Validated records plus the existing file-validation summary."""

    validation: JsonlValidationResult
    records: tuple[_ModelT, ...]


def _field_path(error_location: tuple[Any, ...]) -> str:
    return ".".join(str(part) for part in error_location)


def _schema_issue(line_number: int, error: Mapping[str, Any]) -> ValidationIssue:
    field = _field_path(error.get("loc", ()))
    return ValidationIssue(
        line_number=line_number,
        code="schema_validation_error",
        field=field or None,
        message=error.get("msg", "Invalid record"),
    )


def _load_typed_jsonl(
    path: str | Path,
    schema_name: str,
    model: type[_ModelT],
    *,
    collect_records: bool,
    allow_empty: bool = True,
) -> _TypedJsonlValidationResult[_ModelT]:
    """Validate JSONL, retaining typed records only when requested."""
    file_path = Path(path)
    issues: list[ValidationIssue] = []
    records: list[_ModelT] = []
    seen_ids: set[str] = set()
    total_lines = 0
    valid_records = 0

    with file_path.open("r", encoding="utf-8") as handle:
        for line_number, raw_line in enumerate(handle, start=1):
            total_lines += 1
            line = raw_line.rstrip("\r\n")

            if not line.strip():
                issues.append(
                    ValidationIssue(
                        line_number=line_number,
                        code="blank_line",
                        message="JSONL files should not contain blank lines",
                    )
                )
                continue

            try:
                payload = decode_json(line)
            except JsonPolicyError as exc:
                issues.append(
                    ValidationIssue(line_number=line_number, code=exc.code, message=str(exc))
                )
                continue
            except json.JSONDecodeError as exc:
                issues.append(
                    ValidationIssue(
                        line_number=line_number,
                        code="malformed_json",
                        message=f"{exc.msg} at column {exc.colno}",
                    )
                )
                continue

            try:
                record = model.model_validate(payload)
            except ValidationError as exc:
                issues.extend(_schema_issue(line_number, error) for error in exc.errors())
                continue

            record_id = str(record.model_dump(include={"id"})["id"])
            if record_id in seen_ids:
                issues.append(
                    ValidationIssue(
                        line_number=line_number,
                        code="duplicate_id",
                        field="id",
                        message=f"Duplicate record id: {record_id}",
                    )
                )
                continue

            seen_ids.add(record_id)
            if collect_records:
                records.append(record)
            valid_records += 1

    if not allow_empty and total_lines == 0:
        issues.append(
            ValidationIssue(
                line_number=0,
                code="empty_file",
                message="JSONL file contains no records",
            )
        )

    return _TypedJsonlValidationResult(
        validation=JsonlValidationResult(
            file_path=str(file_path),
            schema_name=schema_name,
            total_lines=total_lines,
            valid_records=valid_records,
            issues=issues,
        ),
        records=tuple(records),
    )


def validate_jsonl(
    path: str | Path,
    schema_name: str = "evaluation",
    *,
    allow_empty: bool = True,
) -> JsonlValidationResult:
    """Validate JSON transport, registered schema, and duplicate record IDs.

    Blank physical lines are invalid. File and UTF-8 decoding failures propagate
    to callers; the CLI converts them to controlled failures without partial counts.
    """

    if schema_name not in SCHEMA_REGISTRY:
        allowed = ", ".join(sorted(SCHEMA_REGISTRY))
        raise ValueError(f"Unknown schema '{schema_name}'. Expected one of: {allowed}")

    return _load_typed_jsonl(
        path,
        schema_name,
        SCHEMA_REGISTRY[schema_name],
        collect_records=False,
        allow_empty=allow_empty,
    ).validation


def format_validation_result(result: JsonlValidationResult) -> str:
    """Format validator output for CLI use."""

    status = "VALID" if result.is_valid else "INVALID"
    lines = [
        f"{status}: {result.file_path}",
        f"Schema: {result.schema_name}",
        f"Valid records: {result.valid_records}/{result.total_lines}",
    ]

    if result.issues:
        lines.append("Issues:")
        for issue in result.issues:
            field = f" [{issue.field}]" if issue.field else ""
            location = f"line {issue.line_number}" if issue.line_number > 0 else "file"
            lines.append(f"- {location}: {issue.code}{field}: {issue.message}")

    return "\n".join(lines)


def create_argument_parser() -> argparse.ArgumentParser:
    """Create the command-line parser shared by module and console entry points."""

    parser = argparse.ArgumentParser(description="Validate synthetic LLM evaluation JSONL files.")
    parser.add_argument("path", help="Path to the JSONL file to validate.")
    parser.add_argument(
        "--schema",
        default="evaluation",
        choices=sorted(SCHEMA_REGISTRY),
        help="Schema to validate against.",
    )
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON output.")
    parser.add_argument(
        "--non-empty",
        action="store_true",
        help="Fail validation when the JSONL file has zero lines.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run JSONL validation and return a process-compatible exit code."""

    args = create_argument_parser().parse_args(argv)
    try:
        result = validate_jsonl(args.path, schema_name=args.schema, allow_empty=not args.non_empty)
    except (OSError, UnicodeDecodeError) as exc:
        code = "invalid_utf8" if isinstance(exc, UnicodeDecodeError) else "file_read_error"
        message = (
            "Input is not valid UTF-8" if code == "invalid_utf8" else "Unable to read input file"
        )
        if args.json:
            print(
                json.dumps(
                    {
                        "file_path": args.path,
                        "schema_name": args.schema,
                        "is_valid": False,
                        "error": {"code": code, "message": message},
                    },
                    indent=2,
                    ensure_ascii=False,
                )
            )
        else:
            print(f"ERROR: {args.path}: {code}: {message}")
        return 1
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(format_validation_result(result))
    return 0 if result.is_valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
