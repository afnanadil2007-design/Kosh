"""Regression tests for explicit provider selection and runtime diagnostics."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from kosh.main import create_app


@pytest.mark.parametrize(
    ("environment", "expected"),
    [
        ({}, "not_configured"),
        ({"GROQ_API_KEY": "synthetic-test-secret"}, "provider_off"),
        ({"KOSH_FREE_MODEL_ENABLED": "1"}, "generation_disabled"),
        (
            {
                "KOSH_FREE_MODEL_ENABLED": "1",
                "KOSH_FREE_MODEL_PLAN": "free-no-billing",
                "KOSH_FREE_MODEL_CONSENT": "synthetic-only",
            },
            "missing_key",
        ),
    ],
)
def test_model_status_reports_why_generation_is_off(tmp_path, monkeypatch, environment, expected):
    for key in (
        "GROQ_API_KEY",
        "KOSH_OLLAMA_ENABLED",
        "KOSH_FREE_MODEL_ENABLED",
        "KOSH_FREE_MODEL_PLAN",
        "KOSH_FREE_MODEL_CONSENT",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    response = TestClient(create_app(Path(tmp_path))).get("/api/companion/model-status")
    assert response.status_code == 200
    assert response.json()["status"] == expected
    assert response.json()["available"] is False
    assert "synthetic-test-secret" not in response.text


def test_explicit_profile_keeps_off_mode_across_invalid_load(tmp_path, monkeypatch):
    import json
    import os
    from datetime import UTC, datetime

    from kosh.provider_config import GROQ_MODEL, GROQ_POLICY, load_groq_profile

    monkeypatch.setattr(os, "environ", os.environ.copy())
    secret = "synthetic-test-key"
    env = tmp_path / "free.env"
    account = tmp_path / "account.json"
    account.write_text(
        json.dumps(
            {
                "provider": "groq-free",
                "model": GROQ_MODEL,
                "plan": "free",
                "billing_enabled": False,
                "model_access_verified": True,
                "quotas_verified": True,
                "data_controls_reviewed": True,
                "verified_at_utc": datetime.now(UTC).isoformat(),
                "limits": {"rpm": 30, "rpd": 1000, "tpm": 8000, "tpd": 200000},
            }
        )
    )
    account.chmod(0o600)
    monkeypatch.setenv("KOSH_FREE_MODEL_ENABLED", "0")
    for field in GROQ_POLICY:
        if field != "KOSH_FREE_MODEL_ENABLED":
            monkeypatch.delenv(field, raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    env.write_text(f"GROQ_API_KEY={secret}\nKOSH_FREE_MODEL_ENABLED=0\n")
    env.chmod(0o600)
    with pytest.raises(ValueError, match="Groq profile requires"):
        load_groq_profile(tmp_path)
    assert os.environ["KOSH_FREE_MODEL_ENABLED"] == "0"
    assert "GROQ_API_KEY" not in os.environ

    env.write_text(
        "".join(f"{key}={value}\n" for key, value in GROQ_POLICY.items())
        + f"GROQ_API_KEY={secret}\nKOSH_NEWS_ENABLED=1\n"
    )
    monkeypatch.setenv("KOSH_NEWS_ENABLED", "0")
    load_groq_profile(tmp_path)
    status = TestClient(create_app(tmp_path / "book")).get("/api/companion/model-status")
    assert status.json()["status"] == "generation_disabled"
    assert not status.json()["available"] and not status.json()["synthetic_session_consent"]
    assert status.json()["model"] == GROQ_MODEL
    assert secret not in status.text
    assert os.environ["KOSH_NEWS_ENABLED"] == "0"
