"""Clean-source verification never inherits private/live production capabilities."""

import importlib.util
from pathlib import Path
from subprocess import CompletedProcess

import pytest


def test_clean_source_runner_disables_all_live_paths_and_installs_mcp(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[2] / "scripts/fresh_checkout.py"
    spec = importlib.util.spec_from_file_location("fresh_checkout", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", tmp_path)
    monkeypatch.setattr(
        module.subprocess,
        "check_output",
        lambda arguments, **kwargs: "" if "status" in arguments else "a" * 40,
    )
    captured = []

    def run(arguments, **kwargs):
        if arguments[:2] == ["git", "clone"]:
            return CompletedProcess(arguments, 0, "", "")
        captured.append((arguments, kwargs["env"]))
        return CompletedProcess(arguments, 1, "intentional tool-boundary stop", "")

    monkeypatch.setattr(module.subprocess, "run", run)
    for variable in (
        "KOSH_OLLAMA_ENABLED",
        "KOSH_MODEL_ENABLED",
        "KOSH_FREE_MODEL_ENABLED",
        "KOSH_ASSISTANT_ENABLED",
        "KOSH_NEWS_ENABLED",
        "KOSH_RESEARCH_LIVE",
        "KOSH_GDELT_ENABLED",
    ):
        monkeypatch.setenv(variable, "1")
    monkeypatch.setenv("KOSH_MODEL_API_KEY", "synthetic-do-not-forward")
    monkeypatch.setenv("KOSH_SEC_CONTACT", "synthetic-do-not-forward")
    with pytest.raises(SystemExit, match="Gate failed"):
        module.main()
    command, environment = captured[0]
    assert command == ["uv", "sync", "--frozen", "--extra", "mcp", "--managed-python"]
    for variable in (
        "KOSH_OLLAMA_ENABLED",
        "KOSH_MODEL_ENABLED",
        "KOSH_FREE_MODEL_ENABLED",
        "KOSH_ASSISTANT_ENABLED",
        "KOSH_NEWS_ENABLED",
        "KOSH_RESEARCH_LIVE",
        "KOSH_GDELT_ENABLED",
    ):
        assert environment[variable] == "0"
    assert "KOSH_MODEL_API_KEY" not in environment
    assert "KOSH_SEC_CONTACT" not in environment
