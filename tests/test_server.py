"""Tests for server wiring: database path resolution."""

from pathlib import Path

from notes_mcp.server import DB_ENV_VAR, DEFAULT_DB_PATH, resolve_db_path


def test_env_var_overrides_default(monkeypatch):
    monkeypatch.setenv(DB_ENV_VAR, "/tmp/custom/notes.db")
    assert resolve_db_path() == Path("/tmp/custom/notes.db")


def test_env_var_expands_home(monkeypatch):
    monkeypatch.setenv(DB_ENV_VAR, "~/x/notes.db")
    assert resolve_db_path() == Path.home() / "x" / "notes.db"


def test_default_is_absolute_home_path(monkeypatch):
    monkeypatch.delenv(DB_ENV_VAR, raising=False)
    resolved = resolve_db_path()
    assert resolved == DEFAULT_DB_PATH
    assert resolved.is_absolute()
