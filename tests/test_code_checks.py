from vi_en_eval.code_checks import (
    CODING_REVIEW_CHECKLIST,
    check_python_syntax,
    validate_json_text,
    validate_jsonl_text,
)


def test_python_syntax_valid_code():
    result = check_python_syntax("def add(a, b):\n    return a + b\n")

    assert result.is_valid
    assert result.code == "valid_python_syntax"


def test_python_syntax_invalid_code():
    result = check_python_syntax("def broken(:\n    pass\n")

    assert not result.is_valid
    assert result.code == "python_syntax_error"
    assert result.message == "Python syntax error: invalid syntax."
    assert result.line_number == 1
    assert result.column == 12


def test_validate_json_text_valid():
    result = validate_json_text('{"winner": "A", "score": 5}')

    assert result.is_valid
    assert result.code == "valid_json"


def test_validate_json_text_invalid():
    result = validate_json_text('{"winner": "A",}')

    assert not result.is_valid
    assert result.code == "invalid_json"
    assert result.line_number == 1
    assert result.column is not None


def test_validate_jsonl_text_reports_each_line():
    content = '{"id": "one"}\n{"id": "two",}\n{"id": "three"}\n'

    results = validate_jsonl_text(content)

    assert len(results) == 3
    assert results[0].is_valid
    assert not results[1].is_valid
    assert results[1].line_number == 2
    assert results[2].is_valid


def test_validate_jsonl_text_rejects_blank_lines():
    content = '{"id": "one"}\n\n{"id": "two"}\n'

    results = validate_jsonl_text(content)

    assert len(results) == 3
    assert results[1].code == "blank_jsonl_line"
    assert results[1].line_number == 2


def test_coding_review_checklist_contains_expected_items():
    assert "Syntax error" in CODING_REVIEW_CHECKLIST
    assert "Unsupported library/function claim" in CODING_REVIEW_CHECKLIST
    assert "Invalid JSON output" in CODING_REVIEW_CHECKLIST


def test_check_python_syntax_handles_null_byte_and_recursion(monkeypatch):
    null_result = check_python_syntax("x = 1\0")
    assert not null_result.is_valid
    assert null_result.code == "python_syntax_error"

    def raise_value_error(_source):
        raise ValueError("source code string cannot contain null bytes")

    monkeypatch.setattr("vi_en_eval.code_checks.ast.parse", raise_value_error)
    value_result = check_python_syntax("x = 1")
    assert not value_result.is_valid
    assert value_result.code == "python_syntax_error"

    def raise_recursion(_source):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr("vi_en_eval.code_checks.ast.parse", raise_recursion)
    deep_result = check_python_syntax("x = 1")
    assert not deep_result.is_valid
    assert deep_result.code == "python_syntax_error"
    assert "nesting" in deep_result.message


def test_validate_json_text_handles_recursion_limit(monkeypatch):
    def raise_recursion(_value):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr("vi_en_eval.code_checks.decode_json", raise_recursion)
    result = validate_json_text('{"a": 1}')
    assert not result.is_valid
    assert result.code == "invalid_json"
    assert "nesting" in result.message
