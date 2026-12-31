"""Exercise release validation using disposable Git repositories."""

import runpy
import subprocess
from pathlib import Path

import pytest

HELPERS = runpy.run_path(str(Path(__file__).parents[1] / "scripts/release_notes.py"))


def git(*args):
    return subprocess.check_output(
        [
            "git",
            "-c",
            "user.name=Release Test",
            "-c",
            "user.email=release-test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            *args,
        ],
        text=True,
    ).strip()


@pytest.fixture
def repository(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    git("init", "--quiet")
    Path("pyproject.toml").write_text('[project]\nversion = "0.5.0"\n')
    git("add", "pyproject.toml")
    git("commit", "--quiet", "-m", "Initial project")
    return tmp_path


@pytest.mark.parametrize(
    "tag", ["v0.5", "v01.5.0", "v0.5.0rc1", "0.5.0", "v0.5.0-extra"]
)
def test_invalid_tag_is_rejected(repository, tag):
    with pytest.raises(ValueError, match="Release tag must"):
        HELPERS["validate"](tag)


def test_version_mismatch_is_rejected(repository):
    with pytest.raises(ValueError, match="package version"):
        HELPERS["validate"]("v0.6.0")


def test_tag_must_point_to_checkout(repository):
    git("tag", "v0.5.0")
    git("commit", "--quiet", "--allow-empty", "-m", "Later commit")
    with pytest.raises(ValueError, match="checked-out commit"):
        HELPERS["validate"]("v0.5.0")


def test_annotated_tag_and_workflow_commit(repository, monkeypatch):
    previous = git("rev-parse", "HEAD")
    git("commit", "--quiet", "--allow-empty", "-m", "Prepare release")
    git("tag", "-a", "v0.5.0", "-m", "Release")
    monkeypatch.setenv("GITHUB_SHA", git("rev-parse", "HEAD"))
    HELPERS["validate"]("v0.5.0")
    monkeypatch.setenv("GITHUB_SHA", previous)
    with pytest.raises(ValueError, match="triggering workflow"):
        HELPERS["validate"]("v0.5.0")


def test_initial_release_includes_full_history(repository):
    git("commit", "--quiet", "--allow-empty", "-m", "Add API")
    git("tag", "v0.5.0")
    HELPERS["validate"]("v0.5.0")
    notes = HELPERS["changelog"]("v0.5.0")
    assert "Initial release" in notes
    assert "Initial project" in notes
    assert "Add API" in notes
    assert "since v0.5.0" not in notes


def test_previous_tag_excludes_current_and_unreachable_versions(repository):
    git("tag", "v0.3.0")
    git("checkout", "--quiet", "-b", "unrelated")
    git("commit", "--quiet", "--allow-empty", "-m", "Unrelated branch")
    git("tag", "v0.4.9")
    git("checkout", "--quiet", "-")
    git("commit", "--quiet", "--allow-empty", "-m", "Earlier release")
    git("tag", "-a", "v0.4.0", "-m", "Previous release")
    git("tag", "not-a-version")
    git("commit", "--quiet", "--allow-empty", "-m", "Add Docker support")
    git("tag", "v0.5.0")
    notes = HELPERS["changelog"]("v0.5.0")
    assert "Changes since v0.4.0" in notes
    assert "Add Docker support" in notes
    assert "Earlier release" not in notes
    assert "Unrelated branch" not in notes
