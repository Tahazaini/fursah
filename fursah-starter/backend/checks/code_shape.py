"""The shape every Python file of the backend keeps: short functions, short modules and no comments.

    cd fursah-starter/backend
    python -m checks.code_shape

Prints one `path:line: message` per problem and exits with status 1 when it finds any.
"""

from __future__ import annotations

import ast
import io
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
CHECKED_FOLDERS = ("app", "prepare", "evals", "checks", "tests")
MAX_FUNCTION_LINES = 60
MAX_MODULE_LINES = 400
TOOL_DIRECTIVES = ("# noqa", "# type:", "# pragma")


@dataclass(frozen=True)
class Problem:
    """One place where a file breaks the shape, and what to do about it."""

    line: int
    message: str


def long_functions(source: str) -> list[Problem]:
    """Every function, method or nested function longer than the limit, counted from its def line to its last line."""
    problems = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            length = node.end_lineno - node.lineno + 1
            if length > MAX_FUNCTION_LINES:
                problems.append(
                    Problem(
                        node.lineno,
                        f"function {node.name} is {length} lines long, the limit is {MAX_FUNCTION_LINES}: "
                        "split it into named steps",
                    )
                )
    return problems


def long_module(source: str) -> list[Problem]:
    """The module itself when it is longer than the limit, reported at its first line past the limit."""
    length = len(source.splitlines())
    if length <= MAX_MODULE_LINES:
        return []
    return [
        Problem(
            MAX_MODULE_LINES + 1,
            f"module is {length} lines long, the limit is {MAX_MODULE_LINES}: split it by responsibility",
        )
    ]


def _is_tool_directive(comment: str, line: int) -> bool:
    return comment.startswith(TOOL_DIRECTIVES) or (line == 1 and comment.startswith("#!"))


def comments(source: str) -> list[Problem]:
    """Every comment that is not an instruction to a tool (noqa, type, pragma) or the shebang on the first line."""
    return [
        Problem(
            token.start[0],
            "comment: say it in a name or a public docstring (only # noqa, # type: and # pragma directives stay)",
        )
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type == tokenize.COMMENT and not _is_tool_directive(token.string, token.start[0])
    ]


def problems_in(source: str) -> list[Problem]:
    """Every problem in one file's text, in line order."""
    found = long_functions(source) + long_module(source) + comments(source)
    return sorted(found, key=lambda problem: problem.line)


def report(root: Path) -> int:
    """Check every Python file in the checked folders under root, print what is wrong, and return the exit status."""
    files = sorted(path for folder in CHECKED_FOLDERS for path in (root / folder).rglob("*.py"))
    if not files:
        print(f"No Python files found under {root} in {', '.join(CHECKED_FOLDERS)}: run this from the backend folder.")
        return 1
    count = 0
    for path in files:
        for problem in problems_in(path.read_text(encoding="utf-8")):
            print(f"{path.relative_to(root).as_posix()}:{problem.line}: {problem.message}")
            count += 1
    if count:
        print(f"\nCode shape: {count} problem(s) in {len(files)} files.")
        return 1
    print(f"Code shape: {len(files)} files, no problems.")
    return 0


if __name__ == "__main__":
    sys.exit(report(BACKEND))
