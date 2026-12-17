"""Packaging and text checks for the public release."""

import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TEXT_SUFFIXES = {".py", ".md", ".yml", ".yaml", ".toml", ".txt", ".json"}


def test_project_metadata():
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["name"] == "droplog2stac"
    assert project["version"] == "0.1.0"
    assert project["requires-python"] == ">=3.11"
    assert project["license"] == "Apache-2.0"
    assert project["authors"] == [{"name": "Parsa Riahi"}]
    assert "Programming Language :: Python :: 3.11" in project["classifiers"]
    assert "Programming Language :: Python :: 3.12" in project["classifiers"]
    assert "Programming Language :: Python :: 3.13" in project["classifiers"]
    assert project["urls"]["Homepage"] == "https://github.com/Priahi/droplog2stac"
    assert project["urls"]["Repository"] == "https://github.com/Priahi/droplog2stac"
    assert project["scripts"]["droplog2stac"] == "droplog2stac.cli:main"


def test_ci_and_publish_workflows():
    ci = (REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    publish = (REPO / ".github/workflows/publish.yml").read_text(encoding="utf-8")
    for version in ("3.11", "3.12", "3.13"):
        assert version in ci
    for command in ("ruff check", "mypy", "pytest", "python -m build", "twine check dist/*"):
        assert command in ci
    assert 'pypa/gh-action-pypi-publish@release/v1' in publish
    assert "id-token: write" in publish
    assert "environment: pypi" in publish
    assert '"v*"' in publish


def test_docs_and_comments_have_no_em_dash():
    offenders: list[str] = []
    roots = [REPO / "src", REPO / "tests", REPO / ".github", REPO]
    files: list[Path] = []
    for root in roots:
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            if any(part in {".git", ".venv", "dist", "build"} for part in path.parts):
                continue
            files.append(path)
    seen: set[Path] = set()
    for path in files:
        if path in seen or path.name == "LICENSE":
            continue
        seen.add(path)
        text = path.read_text(encoding="utf-8")
        if "\u2014" in text or "\u2013" in text:
            offenders.append(str(path.relative_to(REPO)))
    assert offenders == []
