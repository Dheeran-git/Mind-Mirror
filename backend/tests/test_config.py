"""Settings: a .env file has to load however it was saved, and the preflight
has to name the mistakes people actually make with it."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from backend import config, preflight

ROOT = Path(__file__).resolve().parents[2]

ENV_TEXT = (
    "FIRST=one\r\n"
    "ANTHROPIC_API_KEY=sk-ant-test\r\n"
    "EMPTY=\r\n"
    "# a comment\r\n"
    'QUOTED="two words"\r\n'
)
ENV_VALUES = {"FIRST": "one", "ANTHROPIC_API_KEY": "sk-ant-test", "EMPTY": "", "QUOTED": "two words"}


@pytest.mark.parametrize(
    "encode",
    [
        lambda t: t.encode("utf-8"),
        lambda t: b"\xef\xbb\xbf" + t.encode("utf-8"),       # Notepad "UTF-8 with BOM"
        lambda t: b"\xff\xfe" + t.encode("utf-16-le"),       # PowerShell 5: echo ... > .env
        lambda t: b"\xfe\xff" + t.encode("utf-16-be"),
        lambda t: t.encode("utf-16-le"),
    ],
    ids=["utf-8", "utf-8-bom", "utf-16-le-bom", "utf-16-be-bom", "utf-16-le-no-bom"],
)
def test_env_file_loads_in_every_encoding_windows_saves(tmp_path, encode):
    path = tmp_path / ".env"
    path.write_bytes(encode(ENV_TEXT))
    assert config.read_env_file(path) == ENV_VALUES


def test_a_missing_or_garbled_env_file_is_no_settings_not_a_crash(tmp_path):
    assert config.read_env_file(tmp_path / "missing") == {}
    (tmp_path / "junk").write_bytes(bytes(range(256)) * 4)
    assert isinstance(config.read_env_file(tmp_path / "junk"), dict)


def test_env_file_wins_over_the_environment_but_an_empty_value_does_not_blank_it(tmp_path, monkeypatch):
    path = tmp_path / ".env"
    path.write_text("MM_TEST_A=from-file\nMM_TEST_B=\nMM_TEST_C=\nMM_TEST_D=  padded  \n", encoding="utf-8")
    for name in ("MM_TEST_A", "MM_TEST_B", "MM_TEST_C", "MM_TEST_D"):
        monkeypatch.setenv(name, "from-environment")
    monkeypatch.delenv("MM_TEST_C")
    config._load_env_file(path)
    assert os.environ["MM_TEST_A"] == "from-file"
    assert os.environ["MM_TEST_B"] == "from-environment"   # "KEY=" in a fresh .env copy
    assert os.environ["MM_TEST_C"] == ""
    assert os.environ["MM_TEST_D"] == "padded"


def test_a_setting_that_is_not_a_number_falls_back_to_the_default(monkeypatch):
    monkeypatch.setenv("MM_TEST_NUMBER", "abc")
    assert config._number("MM_TEST_NUMBER", 30.0) == 30.0
    monkeypatch.setenv("MM_TEST_NUMBER", " 45 ")
    assert config._number("MM_TEST_NUMBER", 30.0) == 45.0
    monkeypatch.setenv("MM_TEST_NUMBER", "")
    assert config._number("MM_TEST_NUMBER", 30.0) == 30.0


def test_a_short_timeout_left_over_from_an_earlier_provider_is_raised():
    """Groq-era .env files carry LLM_TIMEOUT_SEC=6, which would time Claude out
    on every request. (A project .env that sets its own value wins over the
    variable passed here, so the check is the floor, not the exact number.)"""
    out = subprocess.run(
        [sys.executable, "-c",
         "from backend import config; print(config.LLM_TIMEOUT_SEC, config.LLM_MODEL)"],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
        env={**os.environ, "LLM_TIMEOUT_SEC": "6", "LLM_MODEL": "", "LOG_LEVEL": "nonsense"},
    )
    assert out.returncode == 0, out.stderr
    timeout, model = out.stdout.split()
    assert float(timeout) >= config.LLM_TIMEOUT_MIN_SEC
    assert model                                     # an empty LLM_MODEL means the default


# ------------------------------------------------------------- preflight

def _config_report(monkeypatch, capsys, project_dir: Path, env_files: list[Path]) -> str:
    monkeypatch.setattr(config, "PROJECT_DIR", project_dir)
    monkeypatch.setattr(config, "ENV_FILES", env_files)
    monkeypatch.setattr(preflight, "_counts", {preflight.OK: 0, preflight.WARN: 0, preflight.FAIL: 0})
    preflight.check_config()
    return capsys.readouterr().out


def test_preflight_names_a_dot_env_that_notepad_saved_as_txt(tmp_path, monkeypatch, capsys):
    (tmp_path / ".env.txt").write_text("ANTHROPIC_API_KEY=sk-ant-x\n", encoding="utf-8")
    out = _config_report(monkeypatch, capsys, tmp_path, [])
    assert "[FAIL]" in out and ".env.txt" in out and "Rename it to .env" in out


def test_preflight_points_out_settings_from_the_earlier_providers(tmp_path, monkeypatch, capsys):
    env = tmp_path / ".env"
    env.write_text("NEBIUS_API_KEY=old\nGROQ_MODEL=llama\nGITHUB_CLIENT_ID=\n", encoding="utf-8")
    out = _config_report(monkeypatch, capsys, tmp_path, [env])
    assert ".env file found" in out
    assert "earlier LLM provider" in out and "NEBIUS_API_KEY" in out and "GROQ_MODEL" in out
    assert "ANTHROPIC_API_KEY" in out


def test_preflight_never_prints_the_key(tmp_path, monkeypatch, capsys):
    secret = "sk-ant-" + "api03-THIS-MUST-NOT-APPEAR"     # in two parts: not a key-shaped literal
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    out = _config_report(monkeypatch, capsys, tmp_path, [])
    assert "API key: set" in out
    assert secret not in out and "THIS-MUST-NOT-APPEAR" not in out


def test_preflight_flags_a_key_or_model_that_cannot_be_anthropics(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "gsk_this_is_a_groq_key")
    monkeypatch.setattr(config, "LLM_ENABLED", True)
    monkeypatch.setattr(config, "LLM_MODEL", "deepseek-ai/DeepSeek-V4-Pro")
    out = _config_report(monkeypatch, capsys, tmp_path, [])
    assert "does not look like an Anthropic key" in out
    assert "not a Claude model" in out
    assert "gsk_this_is_a_groq_key" not in out
