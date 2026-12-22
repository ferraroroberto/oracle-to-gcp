"""Local LLM hub client used as a stateless translation function."""

from __future__ import annotations

import http.client
import json
import time
from dataclasses import dataclass
from typing import Any

from src.config import LLM_BASE_URL, LLM_MAX_TOKENS, LLM_MODEL, LLM_TIMEOUT_SECONDS
from src.pipeline_config import LLMConfig
from src.safe_outbound import OutboundRefused, fetch
from src.secrets import get_env_secret

# The hub logs this on every request row, so each feature that calls it stays traceable.
# term-app-exempt: the hub-client-id convention requires this public repo's own name here
CLIENT_ID_PREFIX = "oracle-to-gcp"


@dataclass(slots=True)
class LLMResponse:
    """Result returned by a translation function call."""

    text: str
    provider: str
    error: str = ""
    endpoint: str = ""
    duration_ms: int = 0
    request_payload: dict[str, Any] | None = None
    response_payload: dict[str, Any] | None = None


class LocalHubClient:
    """Small client for the local hub at 127.0.0.1:8000.

    Supports both the OpenAI-shape ``/v1/chat/completions`` endpoint
    (``request_format="openai_chat"``, the default) and the Anthropic-shape
    ``/v1/messages`` endpoint (``request_format="anthropic_messages"``).
    """

    def __init__(
        self,
        base_url: str = LLM_BASE_URL,
        model: str = LLM_MODEL,
        timeout: float = LLM_TIMEOUT_SECONDS,
        temperature: float = 0,
        system_message: str | None = None,
        user_prompt_template: str | None = None,
        extra_parameters: dict[str, Any] | None = None,
        api_key_env_var: str = "LLM_API_KEY",
        authorization_header_env_var: str = "",
        request_format: str = "openai_chat",
        max_tokens: int = LLM_MAX_TOKENS,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.temperature = temperature
        # Defaults come from LLMConfig() (single source of truth for the
        # default prompt text) rather than being hardcoded a second time here.
        self.system_message = system_message or LLMConfig().system_message
        self.user_prompt_template = user_prompt_template or LLMConfig().user_prompt_template
        self.extra_parameters = extra_parameters or {}
        self.api_key_env_var = api_key_env_var
        self.authorization_header_env_var = authorization_header_env_var
        self.request_format = request_format
        self.max_tokens = max_tokens

    @classmethod
    def from_config(cls, config: LLMConfig) -> LocalHubClient:
        """Create a client from disk-backed pipeline config."""
        return cls(
            base_url=config.base_url,
            model=config.model,
            timeout=config.timeout_seconds,
            temperature=config.temperature,
            system_message=config.system_message,
            user_prompt_template=config.user_prompt_template,
            extra_parameters=config.extra_parameters,
            api_key_env_var=config.api_key_env_var,
            authorization_header_env_var=config.authorization_header_env_var,
            request_format=config.request_format,
        )

    def translate(self, oracle_sql: str, mapping: dict[str, str]) -> LLMResponse:
        """Call the local hub once and return the raw text response."""
        mapping_json = json.dumps(mapping, sort_keys=True)
        prompt = self.user_prompt_template.format(
            mapping_json=mapping_json,
            oracle_sql=oracle_sql,
        )
        return self._call(self.system_message, prompt, feature="sql-translation", strip_sql_fence=True)

    def complete(self, system_message: str, user_message: str, *, feature: str) -> LLMResponse:
        """Call the local hub once with an arbitrary system/user message pair.

        ``feature`` names the caller in the ``X-Client-Id`` header the hub logs.
        """
        return self._call(system_message, user_message, feature=feature, strip_sql_fence=False)

    def _call(
        self, system_message: str, user_message: str, *, feature: str, strip_sql_fence: bool
    ) -> LLMResponse:
        if self.request_format == "anthropic_messages":
            endpoint = f"{self.base_url}/v1/messages"
            payload = {
                "model": self.model,
                "max_tokens": self.max_tokens,
                "temperature": self.temperature,
                "system": system_message,
                "messages": [{"role": "user", "content": user_message}],
                **self.extra_parameters,
            }
            extract_text = _extract_anthropic_messages_text
        else:
            endpoint = f"{self.base_url}/v1/chat/completions"
            payload = {
                "model": self.model,
                "temperature": self.temperature,
                "messages": [
                    {"role": "system", "content": system_message},
                    {"role": "user", "content": user_message},
                ],
                **self.extra_parameters,
            }
            extract_text = _extract_openai_chat_text

        started = time.perf_counter()
        try:
            # The hub is a sibling service on this PC whose URL is an editable setting, so the call goes
            # through the SSRF-safe helper with loopback allowed: a setting that names the LAN or a cloud
            # metadata address is refused instead of fetched.
            response = fetch(
                endpoint,
                method="POST",
                body=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": self._authorization_header(),
                    "X-Client-Id": f"{CLIENT_ID_PREFIX}/{feature}",
                },
                timeout=self.timeout,
                allow_loopback=True,
            )
            if not 200 <= response.status < 300:
                raise OSError(f"HTTP Error {response.status}")
            body = json.loads(response.body.decode("utf-8"))
        except (
            OSError,
            OutboundRefused,
            http.client.HTTPException,
            TimeoutError,
            UnicodeDecodeError,
            json.JSONDecodeError,
        ) as exc:
            return LLMResponse(
                text="",
                provider="local-hub",
                error=str(exc),
                endpoint=endpoint,
                duration_ms=_elapsed_ms(started),
                request_payload=payload,
            )

        try:
            text = extract_text(body)
        except (KeyError, IndexError, TypeError) as exc:
            return LLMResponse(
                text="",
                provider="local-hub",
                error=f"unexpected response: {exc}",
                endpoint=endpoint,
                duration_ms=_elapsed_ms(started),
                request_payload=payload,
                response_payload=body,
            )
        return LLMResponse(
            text=_strip_sql_fence(text) if strip_sql_fence else text,
            provider="local-hub",
            endpoint=endpoint,
            duration_ms=_elapsed_ms(started),
            request_payload=payload,
            response_payload=body,
        )

    def _authorization_header(self) -> str:
        if self.authorization_header_env_var:
            value = get_env_secret(self.authorization_header_env_var)
            if value:
                return value
        if self.api_key_env_var:
            value = get_env_secret(self.api_key_env_var)
            if value:
                return f"Bearer {value}"
        return "Bearer local-dummy"


def _extract_openai_chat_text(body: dict[str, Any]) -> str:
    return str(body["choices"][0]["message"]["content"]).strip()


def _extract_anthropic_messages_text(body: dict[str, Any]) -> str:
    return str(body["content"][0]["text"]).strip()


def _strip_sql_fence(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3:
            return "\n".join(lines[1:-1]).strip()
    return stripped


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
