"""CLI smoke tests. Subprocesses see the src tree and do not use the network."""

import os
import subprocess
import sys
import tomllib
from pathlib import Path

from droplog2stac.version import __version__

REPO = Path(__file__).resolve().parents[1]


def _run(args, cwd=REPO):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO / "src") + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "droplog2stac", *args],
        cwd=cwd,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def test_version_matches_pyproject():
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["version"] == __version__


def test_help_and_version():
    help_run = _run(["--help"])
    assert help_run.returncode == 0
    assert "build" in help_run.stdout
    assert "validate" in help_run.stdout
    version = _run(["--version"])
    assert version.returncode == 0
    assert __version__ in version.stdout


def test_build_and_validate_smoke(tmp_path, fixtures):
    out = tmp_path / "stac"
    build = _run(
        [
            "build",
            "--log",
            str(fixtures / "sample.dlog"),
            "--camera",
            str(fixtures / "camera.json"),
            "--out",
            str(out),
        ]
    )
    assert build.returncode == 0, build.stderr
    assert "Wrote 3 STAC 1.1.0 items" in build.stdout
    validate = _run(["validate", str(out)])
    assert validate.returncode == 0, validate.stderr
    assert "Valid catalog" in validate.stdout


def test_gpx_cli_build_and_validate(tmp_path, fixtures):
    out = tmp_path / "gpx"
    build = _run(
        [
            "build",
            "--log",
            str(fixtures / "survey.gpx"),
            "--camera",
            str(fixtures / "camera.json"),
            "--ground-elevation",
            "76.3",
            "--out",
            str(out),
        ]
    )
    assert build.returncode == 0, build.stderr
    assert "Wrote 4 STAC 1.1.0 items" in build.stdout
    validate = _run(["validate", str(out)])
    assert validate.returncode == 0, validate.stderr


def test_validate_missing_and_build_missing_log(tmp_path):
    missing = _run(["validate", str(tmp_path / "empty")])
    assert missing.returncode == 1
    assert "missing collection.json" in missing.stderr
    build = _run(["build", "--log", str(tmp_path / "nope.dlog"), "--out", str(tmp_path / "out")])
    assert build.returncode == 2
    assert "error:" in build.stderr
