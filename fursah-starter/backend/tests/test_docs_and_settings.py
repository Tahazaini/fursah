"""The documents, the settings template and the interface labels agree with the code."""

from __future__ import annotations

import argparse
import importlib
from pathlib import Path
import re
import shlex
import sys

import pytest

from app.infrastructure.config import Settings
from app.infrastructure.errors import ErrorCode

BACKEND = Path(__file__).resolve().parents[1]
STARTER = BACKEND.parent
REPO = STARTER.parent
FRONTEND = STARTER / "frontend"

DOCS = sorted(
    path
    for path in [*REPO.glob("README*.md"), *STARTER.rglob("*.md")]
    if "node_modules" not in path.parts and ".venv" not in path.parts and ".pytest_cache" not in path.parts
)
BACKEND_READMES = [BACKEND / "README.md", BACKEND / "README.ar.md"]

ALTERNATIVE_KEY_NAME = "FURSAH_MODEL_API_KEY"
CODES_RAISED_ONLY_IN_THE_BROWSER = {
    "FURSAH_NETWORK_ERROR",
    "FURSAH_TIMEOUT",
    "FURSAH_BAD_RESPONSE",
    "FURSAH_CONFIG_ERROR",
    "FURSAH_REQUEST_ID_MISMATCH",
}
CODES_THE_SHARED_INTERFACE_STILL_LABELS = {"FURSAH_NOT_IMPLEMENTED"}
CODES_THE_SHARED_INTERFACE_SHOWS_ITS_GENERIC_LINE_FOR = {
    "FURSAH_MODEL_NOT_CONFIGURED",
    "FURSAH_MODEL_NO_CREDITS",
    "FURSAH_MODEL_REQUEST_REFUSED",
}
EXAMPLE_SEARCHES_OF_THE_SHARED_INTERFACE = [
    "أبحث عن نشاط في استعلامات SQL للبيانات في الأحساء",
    "أبحث عن نشاط في مقدمة في Python خلال شهر ديسمبر 2026",
    "فرص صحية في أبها أو عن بعد",
]
WRITTEN_WHEN_THE_PROJECT_RUNS = {
    ".env",
    "backend/.env",
    "dist/",
    "node_modules/",
    "backend/evals/results/",
    "evals/results/",
    "prepared/lesson_sample.json",
    "prepared/source_preparation.json",
}
PATH_SUFFIXES = (
    ".py",
    ".ts",
    ".tsx",
    ".cjs",
    ".json",
    ".jsonl",
    ".md",
    ".txt",
    ".csv",
    ".ipynb",
    ".ps1",
    ".yml",
    ".css",
    ".html",
)
SEARCH_ROOTS = (REPO, STARTER, BACKEND, BACKEND / "app", FRONTEND, FRONTEND / "src", STARTER / "data", STARTER / "day4")


def _doc_id(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


def _error_codes() -> set[str]:
    return {value for name, value in vars(ErrorCode).items() if name.isupper() and isinstance(value, str)}


def _fenced_blocks(text: str, language: str | None = None) -> list[str]:
    blocks = re.findall(r"```([^\n]*)\n(.*?)```", text, flags=re.S)
    return [body for info, body in blocks if language is None or info.strip() == language]


def _prose(text: str) -> str:
    return re.sub(r"```[^\n]*\n.*?```", "", text, flags=re.S)


def _inline_code(text: str) -> list[str]:
    return re.findall(r"`([^`\n]+)`", _prose(text))


def _exists_somewhere(relative: str, doc: Path) -> bool:
    return any((root / relative).exists() for root in (doc.parent, *SEARCH_ROOTS))


def _heading_anchors(path: Path) -> set[str]:
    text = _prose(path.read_text(encoding="utf-8"))
    anchors = set(re.findall(r"<a\s+id=\"([^\"]+)\"", text))
    seen: dict[str, int] = {}
    for heading in re.findall(r"^#{1,6}\s+(.+?)\s*$", text, flags=re.M):
        plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).replace("`", "").replace("*", "")
        slug = re.sub(r"[^\w\- ]", "", plain.lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        anchors.add(slug if count == 0 else f"{slug}-{count}")
    return anchors


def _links(text: str) -> list[str]:
    return re.findall(r"(?<!\!)\[[^\]]*\]\(([^)\s]+)\)", _prose(text))


def test_every_backend_error_code_has_an_arabic_message_in_the_interface():
    labels = (FRONTEND / "src" / "labels.ts").read_text(encoding="utf-8")
    table = labels[labels.index("ERROR_MESSAGES") :]
    labelled = set(re.findall(r"^\s*(FURSAH_[A-Z_]+):", table, flags=re.M))
    missing = _error_codes() - labelled - CODES_THE_SHARED_INTERFACE_SHOWS_ITS_GENERIC_LINE_FOR
    assert not missing, f"labels.ts has no message for: {sorted(missing)}"
    unknown = labelled - _error_codes() - CODES_RAISED_ONLY_IN_THE_BROWSER - CODES_THE_SHARED_INTERFACE_STILL_LABELS
    assert not unknown, f"labels.ts has a message for a code no layer raises: {sorted(unknown)}"


def test_interface_error_messages_name_no_setting_and_no_file():
    labels = (FRONTEND / "src" / "labels.ts").read_text(encoding="utf-8")
    table = labels[labels.index("ERROR_MESSAGES") :]
    messages = re.findall(r"^\s*FURSAH_[A-Z_]+:\s*'([^']*)'", table, flags=re.M)
    assert messages
    leaking = [text for text in messages if re.search(r"[A-Z]{2,}_[A-Z_]+|\.env|\.ts\b|\.py\b|backend/", text)]
    assert not leaking, f"messages shown to users must not name settings or files: {leaking}"


def _example_assignments() -> dict[str, str]:
    lines = (BACKEND / ".env.example").read_text(encoding="utf-8").splitlines()
    pairs = (line.split("=", 1) for line in lines if "=" in line and not line.lstrip().startswith("#"))
    return {name.strip(): value.strip() for name, value in pairs}


def _setting_names() -> set[str]:
    names = set()
    for field_name, field in Settings.model_fields.items():
        alias = field.validation_alias
        names.add(alias if isinstance(alias, str) else f"FURSAH_{field_name.upper()}")
    return names


def test_env_example_lists_every_setting_and_nothing_else():
    example = _example_assignments()
    missing = _setting_names() - set(example) - {ALTERNATIVE_KEY_NAME}
    assert not missing, f".env.example does not list: {sorted(missing)}"
    unknown = set(example) - _setting_names()
    assert not unknown, f".env.example lists names the settings do not read: {sorted(unknown)}"
    assert example["OPENROUTER_API_KEY"] == ""
    assert ALTERNATIVE_KEY_NAME in (BACKEND / ".env.example").read_text(encoding="utf-8")


def test_env_example_loads_as_valid_settings():
    settings = Settings(_env_file=BACKEND / ".env.example")
    assert settings.evaluation_time is not None


@pytest.mark.parametrize("readme", BACKEND_READMES, ids=_doc_id)
def test_backend_readme_error_table_lists_exactly_the_error_codes(readme):
    documented = set()
    code_column = None
    for line in readme.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if not line.startswith("|"):
            code_column = None
        elif "`error_code`" in cells:
            code_column = cells.index("`error_code`")
        elif code_column is not None:
            documented.update(re.findall(r"`(FURSAH_[A-Z_]+)`", cells[code_column]))
    assert documented == _error_codes(), (
        f"missing: {sorted(_error_codes() - documented)}; unknown: {sorted(documented - _error_codes())}"
    )


class _ArgumentsAccepted(Exception):
    pass


def _documented_commands() -> list[tuple[str, str]]:
    commands = []
    for doc in DOCS:
        text = doc.read_text(encoding="utf-8")
        candidates = [
            line.strip() for block in _fenced_blocks(text, "bash") for line in block.splitlines()
        ] + _inline_code(text)
        for candidate in candidates:
            match = re.search(r"\bpython -m ((?:app|evals)\.[\w.]+.*)$", candidate)
            if match:
                commands.append((_doc_id(doc), match.group(1).strip()))
    return sorted(set(commands))


@pytest.mark.parametrize(("doc", "command"), _documented_commands(), ids=lambda value: value[:70])
def test_documented_command_is_accepted_by_its_module_and_names_files_that_exist(doc, command, monkeypatch):
    module_name, *arguments = shlex.split(command)
    text = (REPO / doc).read_text(encoding="utf-8")
    for argument in arguments:
        if not argument.endswith(PATH_SUFFIXES) or (BACKEND / argument).exists():
            continue
        told_to_create = re.search(rf"(?i)(create|أنشئ)[^\n]*`[^`\n]*{re.escape(Path(argument).name)}`", text)
        assert told_to_create, (
            f"{doc}: `{command}` names {argument}, which does not exist and the doc never says to create it"
        )

    module = importlib.import_module(module_name)
    real_parse = argparse.ArgumentParser.parse_args

    def parse_then_stop(parser, args=None, namespace=None):
        real_parse(parser, args, namespace)
        raise _ArgumentsAccepted

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", parse_then_stop)
    monkeypatch.setattr(sys, "argv", [module_name, *arguments])
    monkeypatch.chdir(BACKEND)
    with pytest.raises(_ArgumentsAccepted):
        module.main()


def _requirements(path: Path) -> set[str]:
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line.startswith("-r "):
            names |= _requirements(path.parent / line[3:].strip())
        elif line:
            names.add(re.split(r"[\[=<>~! ]", line, maxsplit=1)[0].lower())
    return names


@pytest.mark.parametrize("readme", BACKEND_READMES, ids=_doc_id)
def test_backend_readme_installs_what_the_tests_and_evals_import(readme):
    commands = [
        line.strip()
        for block in _fenced_blocks(readme.read_text(encoding="utf-8"), "bash")
        for line in block.splitlines()
    ]
    files = [match.group(1) for line in commands if (match := re.search(r"pip install -r (\S+)", line))]
    installed = set().union(*(_requirements(BACKEND / name) for name in files))
    assert {"pytest", "opentelemetry-sdk"} <= installed, f"{_doc_id(readme)} installs only {files}"


@pytest.mark.parametrize("doc", DOCS, ids=_doc_id)
def test_relative_links_and_anchors_resolve(doc):
    broken = []
    for target in _links(doc.read_text(encoding="utf-8")):
        if re.match(r"[a-z][a-z0-9+.-]*:", target):
            continue
        path_part, _, anchor = target.partition("#")
        linked = (doc.parent / path_part).resolve() if path_part else doc
        if not linked.exists():
            broken.append(f"{target} (no such file)")
        elif anchor and linked.suffix == ".md" and anchor not in _heading_anchors(linked):
            broken.append(f"{target} (no such heading)")
    assert not broken, f"{_doc_id(doc)}: {broken}"


def _named_paths(doc: Path) -> set[str]:
    text = doc.read_text(encoding="utf-8")
    named = set()
    for token in _inline_code(text):
        for part in re.split(r"\s*/\s+|\s+", token):
            candidate = part.lstrip("('\"").rstrip("'\".,;:)")
            if "\\" in candidate:
                continue
            if candidate.endswith(PATH_SUFFIXES) or (candidate.endswith("/") and re.fullmatch(r"[\w./-]+", candidate)):
                named.add(candidate)
    for block in _fenced_blocks(text):
        if "├──" in block or "└──" in block:
            named.update(re.findall(r"[├└]── ([\w.-]+/?)", block))
    return {
        name
        for name in named
        if not re.search(r"[<>*{}$]|^https?:|^-", name) and name not in WRITTEN_WHEN_THE_PROJECT_RUNS
    }


@pytest.mark.parametrize("doc", DOCS, ids=_doc_id)
def test_documents_name_only_files_that_exist(doc):
    text = doc.read_text(encoding="utf-8")
    missing = []
    for name in sorted(_named_paths(doc)):
        relative = name.rstrip("/")
        found = _exists_somewhere(relative, doc) or ("/" not in relative and any(STARTER.rglob(relative)))
        told_to_create = re.search(rf"(?i)(create|أنشئ)[^\n]*`[^`\n]*{re.escape(Path(relative).name)}", text)
        if not found and not told_to_create:
            missing.append(name)
    assert not missing, f"{_doc_id(doc)} names files that do not exist: {missing}"


def _arabic_twin(english: Path) -> Path:
    return english.with_name(english.name.replace(".md", ".ar.md"))


@pytest.mark.parametrize(
    "english",
    [doc for doc in DOCS if not doc.name.endswith(".ar.md") and _arabic_twin(doc).exists()],
    ids=_doc_id,
)
def test_arabic_twin_has_the_same_code_blocks(english):
    arabic = _arabic_twin(english)
    blocks_en = _fenced_blocks(english.read_text(encoding="utf-8"))
    blocks_ar = _fenced_blocks(arabic.read_text(encoding="utf-8"))
    assert len(blocks_en) == len(blocks_ar), (
        f"{_doc_id(english)} has {len(blocks_en)} code blocks, its twin has {len(blocks_ar)}"
    )
    different = [index for index, (a, b) in enumerate(zip(blocks_en, blocks_ar), 1) if a != b]
    assert not different, f"{_doc_id(english)}: code blocks {different} differ in the Arabic twin"


def test_the_tests_do_not_read_the_developers_env_file():
    from app.infrastructure.config import Settings

    assert Settings.model_config.get("env_file") is None


def _example_searches() -> list[str]:
    source = (FRONTEND / "src" / "opportunities" / "SearchForm.tsx").read_text(encoding="utf-8")
    block = source[source.index("const EXAMPLES = [") :].split("];")[0]
    return re.findall(r"'([^']+)'", block)


def test_every_example_search_in_the_interface_finds_opportunities_on_the_shipped_data(monkeypatch):
    from app import main
    from conftest import DEFAULT_NOW, api_request
    from model_fakes import fake_readings

    monkeypatch.setattr(main.settings, "evaluation_time", DEFAULT_NOW)
    examples = _example_searches()
    assert examples == EXAMPLE_SEARCHES_OF_THE_SHARED_INTERFACE
    sql, python, health = examples
    fake_readings(
        monkeypatch,
        {
            sql: {"cities": ["الأحساء"], "topic": "استعلامات SQL للبيانات", "search_terms": ["استعلامات SQL", "SQL"]},
            python: {
                "available_from": "2026-12-01",
                "available_to": "2026-12-31",
                "beginner": True,
                "topic": "مقدمة في Python",
                "search_terms": ["Python", "بايثون"],
            },
            health: {
                "delivery_modes": ["in_person", "online"],
                "cities": ["أبها"],
                "topic": "صحية",
                "search_terms": ["صحية", "health"],
            },
        },
    )

    answers = {}
    for query in examples:
        reply = api_request("POST", "/api/v1/discover", json={"query": query, "profile": {}, "constraints": {}})
        body = reply.json()
        answers[query] = (reply.status_code, body["status"], len(body["recommendations"]))

    assert all(answer[:2] == (200, "ok") and answer[2] > 0 for answer in answers.values()), answers
