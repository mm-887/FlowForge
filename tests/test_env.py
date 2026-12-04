"""Tests for loading a .env file (app/env.py).

Run from the repo root:  python -m pytest tests -v

WHY: the backend reads CLERK_JWT_KEY from the environment, and without it every
request is a 500. Loading it from a git-ignored .env saves typing it into each
terminal, but only if it behaves: a multi-line PEM must survive, a variable that
is already set must win (so a terminal override still works), and a missing
file must not crash startup (production has no .env).

CONTRACT
    load_env(path=ENV_FILE) -> bool
        reads KEY=VALUE lines from `path` into os.environ
        returns True if the file existed, False if not
        never replaces a variable that is already set
    ENV_FILE is <repo root>/.env, independent of the current directory.
"""

import os
from pathlib import Path

from app.auth import public_key_from_env
from app.env import ENV_FILE, load_env

PEM = "-----BEGIN PUBLIC KEY-----\nAAAA\nBBBB\n-----END PUBLIC KEY-----"


def forget(monkeypatch, *names):
    """Make sure `names` are unset now AND are restored to unset after the test,
    because load_env writes to the real os.environ."""
    for name in names:
        monkeypatch.setenv(name, "placeholder")  # records "was unset" for teardown
        monkeypatch.delenv(name)


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(text, encoding="utf-8")
    return path


def test_the_env_file_is_at_the_repo_root():
    assert ENV_FILE.name == ".env"
    assert (ENV_FILE.parent / "app").is_dir()      # the folder that holds app/
    assert (ENV_FILE.parent / "requirements.txt").exists()


def test_values_are_loaded_into_the_environment(tmp_path, monkeypatch):
    forget(monkeypatch, "FF_TEST_A", "FF_TEST_B")
    assert load_env(write(tmp_path, "FF_TEST_A=one\nFF_TEST_B=two\n")) is True
    assert os.environ["FF_TEST_A"] == "one"
    assert os.environ["FF_TEST_B"] == "two"


def test_a_variable_that_is_already_set_wins(tmp_path, monkeypatch):
    monkeypatch.setenv("FF_TEST_A", "from the terminal")
    load_env(write(tmp_path, "FF_TEST_A=from the file\n"))
    assert os.environ["FF_TEST_A"] == "from the terminal"


def test_a_missing_file_is_fine(tmp_path):
    assert load_env(tmp_path / "does-not-exist.env") is False


def test_an_empty_file_is_fine(tmp_path):
    assert load_env(write(tmp_path, "")) is False


def test_comments_and_blank_lines_are_ignored(tmp_path, monkeypatch):
    forget(monkeypatch, "FF_TEST_A")
    load_env(write(tmp_path, "# a comment\n\nFF_TEST_A=yes\n"))
    assert os.environ["FF_TEST_A"] == "yes"


def test_a_quoted_multiline_pem_survives_intact(tmp_path, monkeypatch):
    forget(monkeypatch, "CLERK_JWT_KEY")
    load_env(write(tmp_path, f'CLERK_JWT_KEY="{PEM}"\n'))
    assert os.environ["CLERK_JWT_KEY"] == PEM
    assert public_key_from_env() == PEM          # and the auth code reads it back


def test_a_one_line_pem_with_escaped_newlines_also_works(tmp_path, monkeypatch):
    forget(monkeypatch, "CLERK_JWT_KEY")
    load_env(write(tmp_path, 'CLERK_JWT_KEY="' + PEM.replace("\n", "\\n") + '"\n'))
    assert public_key_from_env() == PEM
