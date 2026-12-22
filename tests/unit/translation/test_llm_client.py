"""Unit tests for src/translation/llm_client.py — request-format dispatch."""

from __future__ import annotations

import json
from typing import Any

import pytest

from src.safe_outbound import Response
from src.translation import llm_client as llm_client_module
from src.translation.llm_client import CLIENT_ID_PREFIX, LocalHubClient


def _patch_fetch(monkeypatch: pytest.MonkeyPatch, body: dict[str, Any], status: int = 200) -> dict[str, Any]:
    """Patch the safe-outbound fetch to return ``body`` and capture the outgoing request."""
    captured: dict[str, Any] = {}

    def fake_fetch(url: str, **kwargs: Any) -> Response:
        captured["url"] = url
        captured["method"] = kwargs["method"]
        captured["payload"] = json.loads(kwargs["body"].decode("utf-8"))
        captured["headers"] = dict(kwargs["headers"])
        captured["allow_loopback"] = kwargs["allow_loopback"]
        return Response(status, {}, json.dumps(body).encode("utf-8"), url)

    monkeypatch.setattr(llm_client_module, "fetch", fake_fetch)
    return captured


def test_openai_chat_is_the_default_request_format(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _patch_fetch(
        monkeypatch,
        {"choices": [{"message": {"content": "SELECT 1"}}]},
    )
    client = LocalHubClient(base_url="http://127.0.0.1:8000", model="test-model")

    result = client.complete("system", "user", feature="unit-test")

    assert captured["url"] == "http://127.0.0.1:8000/v1/chat/completions"
    assert captured["payload"]["messages"] == [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "user"},
    ]
    assert "system" not in captured["payload"]
    assert result.text == "SELECT 1"
    assert result.error == ""


def test_anthropic_messages_request_format_hits_v1_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _patch_fetch(
        monkeypatch,
        {"content": [{"type": "text", "text": "SELECT 1"}]},
    )
    client = LocalHubClient(
        base_url="http://127.0.0.1:8000",
        model="test-model",
        request_format="anthropic_messages",
    )

    result = client.complete("system", "user", feature="unit-test")

    assert captured["url"] == "http://127.0.0.1:8000/v1/messages"
    assert captured["payload"]["system"] == "system"
    assert captured["payload"]["messages"] == [{"role": "user", "content": "user"}]
    assert captured["payload"]["max_tokens"] == llm_client_module.LLM_MAX_TOKENS
    assert result.text == "SELECT 1"
    assert result.error == ""


def test_anthropic_messages_extra_parameters_override_max_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _patch_fetch(
        monkeypatch,
        {"content": [{"type": "text", "text": "ok"}]},
    )
    client = LocalHubClient(
        base_url="http://127.0.0.1:8000",
        request_format="anthropic_messages",
        extra_parameters={"max_tokens": 128},
    )

    client.complete("system", "user", feature="unit-test")

    assert captured["payload"]["max_tokens"] == 128


def test_anthropic_messages_unexpected_response_shape_is_reported_as_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fetch(monkeypatch, {"unexpected": "shape"})
    client = LocalHubClient(base_url="http://127.0.0.1:8000", request_format="anthropic_messages")

    result = client.complete("system", "user", feature="unit-test")

    assert result.text == ""
    assert "unexpected response" in result.error


def test_from_config_propagates_request_format(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _patch_fetch(
        monkeypatch,
        {"content": [{"type": "text", "text": "ok"}]},
    )
    from src.pipeline_config import LLMConfig

    config = LLMConfig(request_format="anthropic_messages")
    client = LocalHubClient.from_config(config)

    client.complete("system", "user", feature="unit-test")

    assert captured["url"].endswith("/v1/messages")


def test_every_hub_request_names_its_feature_in_x_client_id(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _patch_fetch(monkeypatch, {"choices": [{"message": {"content": "SELECT 1"}}]})
    client = LocalHubClient(base_url="http://127.0.0.1:8000")

    client.complete("system", "user", feature="query-cost-audit")
    assert captured["headers"]["X-Client-Id"] == f"{CLIENT_ID_PREFIX}/query-cost-audit"

    client.translate("SELECT 1 FROM dual", {})
    assert captured["headers"]["X-Client-Id"] == f"{CLIENT_ID_PREFIX}/sql-translation"


def test_hub_call_is_a_loopback_only_post(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _patch_fetch(monkeypatch, {"choices": [{"message": {"content": "SELECT 1"}}]})

    LocalHubClient(base_url="http://127.0.0.1:8000").complete("system", "user", feature="unit-test")

    assert captured["method"] == "POST"
    assert captured["allow_loopback"] is True


def test_http_error_status_is_reported_as_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_fetch(monkeypatch, {"error": "boom"}, status=500)

    result = LocalHubClient(base_url="http://127.0.0.1:8000").complete("system", "user", feature="unit-test")

    assert result.text == ""
    assert "HTTP Error 500" in result.error


@pytest.mark.parametrize(
    ("hub_url", "reason"),
    [
        ("http://169.254.169.254", "metadata_address"),
        ("http://192.168.1.20:8000", "private_address"),
        ("http://user:pw@127.0.0.1:8000", "credentials_in_url"),
        ("ftp://127.0.0.1:8000", "bad_scheme"),
    ],
)
def test_hub_url_naming_a_non_loopback_target_is_refused_without_a_request(hub_url: str, reason: str) -> None:
    result = LocalHubClient(base_url=hub_url).complete("system", "user", feature="unit-test")

    assert result.text == ""
    assert reason in result.error
