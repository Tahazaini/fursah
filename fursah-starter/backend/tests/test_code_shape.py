from __future__ import annotations

import pytest

from checks import code_shape
import ast
from pathlib import Path


def _function_of(lines: int) -> str:
    return "def step():\n" + "    pass\n" * (lines - 1)


def test_a_function_is_reported_only_past_the_limit():
    assert code_shape.long_functions(_function_of(code_shape.MAX_FUNCTION_LINES)) == []

    (problem,) = code_shape.long_functions("import os\n\n\n" + _function_of(code_shape.MAX_FUNCTION_LINES + 1))

    assert problem.line == 4
    assert "function step is 61 lines long, the limit is 60" in problem.message
    assert "split it into named steps" in problem.message


def test_methods_async_functions_and_nested_functions_are_measured_too():
    body = "        pass\n" * code_shape.MAX_FUNCTION_LINES
    source = (
        f"class Reader:\n    async def read(self):\n{body}\n\ndef outer():\n    def inner():\n{body}    return inner\n"
    )

    assert {problem.message.split()[1] for problem in code_shape.long_functions(source)} == {"read", "outer", "inner"}


def test_a_module_is_reported_only_past_the_limit():
    assert code_shape.long_module("x = 1\n" * code_shape.MAX_MODULE_LINES) == []

    (problem,) = code_shape.long_module("x = 1\n" * (code_shape.MAX_MODULE_LINES + 20))

    assert problem.line == code_shape.MAX_MODULE_LINES + 1
    assert "module is 420 lines long, the limit is 400" in problem.message
    assert "split it by responsibility" in problem.message


def test_a_comment_is_reported_with_its_line_and_what_to_do():
    source = 'x = 1\ny = 2  # doubled below\n# a note on its own line\nz = "# not a comment"\n'

    problems = code_shape.comments(source)

    assert [problem.line for problem in problems] == [2, 3]
    assert all("say it in a name or a public docstring" in problem.message for problem in problems)


@pytest.mark.parametrize(
    "source",
    [
        "#!/usr/bin/env python3\nx = 1\n",
        "import os  # noqa: F401 - imported for its side effect\n",
        "x = compute()  # type: ignore[no-untyped-call]\n",
        "if debug:  # pragma: no cover\n    pass\n",
        'def area():\n    """Width times height."""\n    return 6\n',
    ],
)
def test_tool_directives_a_first_line_shebang_and_docstrings_are_not_comments(source):
    assert code_shape.comments(source) == []


def test_a_shebang_after_the_first_line_is_a_comment():
    assert [problem.line for problem in code_shape.comments("x = 1\n#!/usr/bin/env python3\n")] == [2]


def test_the_report_lists_every_problem_as_path_line_message_and_fails(tmp_path, capsys):
    (tmp_path / "app" / "domain").mkdir(parents=True)
    (tmp_path / "tests").mkdir()
    (tmp_path / "scratch").mkdir()
    (tmp_path / "app" / "domain" / "rules.py").write_text("x = 1  # why\n" + _function_of(61), encoding="utf-8")
    (tmp_path / "tests" / "test_rules.py").write_text("y = 2\n" * 401, encoding="utf-8")
    (tmp_path / "scratch" / "notes.py").write_text("# outside the checked folders\n", encoding="utf-8")

    status = code_shape.report(tmp_path)

    lines = capsys.readouterr().out.splitlines()
    assert status == 1
    assert lines[0].startswith("app/domain/rules.py:1: comment")
    assert lines[1].startswith("app/domain/rules.py:2: function step is 61 lines long")
    assert lines[2].startswith("tests/test_rules.py:401: module is 401 lines long")
    assert lines[-1] == "Code shape: 3 problem(s) in 2 files."


def test_the_report_passes_a_clean_tree_and_refuses_an_empty_one(tmp_path, capsys):
    assert code_shape.report(tmp_path) == 1
    assert "No Python files found" in capsys.readouterr().out

    (tmp_path / "evals").mkdir()
    (tmp_path / "evals" / "graders.py").write_text('"""Graders."""\n\nGRADERS = []\n', encoding="utf-8")

    assert code_shape.report(tmp_path) == 0
    assert capsys.readouterr().out == "Code shape: 1 files, no problems.\n"


TESTS_DIR = Path(__file__).resolve().parent


def _text_mode_calls_without_encoding(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        is_method = isinstance(func, ast.Attribute)
        name = func.attr if is_method else getattr(func, "id", "")
        if name not in {"read_text", "write_text", "open"}:
            continue
        keywords = {kw.arg for kw in node.keywords}
        if "encoding" in keywords or None in keywords:
            continue
        if name == "open":
            mode_pos = 0 if is_method else 1
            mode_node = node.args[mode_pos] if len(node.args) > mode_pos else None
            for kw in node.keywords:
                if kw.arg == "mode":
                    mode_node = kw.value
            if isinstance(mode_node, ast.Constant) and isinstance(mode_node.value, str) and "b" in mode_node.value:
                continue
        offenders.append(node.lineno)
    return offenders


def test_all_backend_tests_use_explicit_utf8_encoding():
    offenders = {
        path.name: lines
        for path in sorted(TESTS_DIR.glob("*.py"))
        if (lines := _text_mode_calls_without_encoding(path))
    }
    assert offenders == {}
