"""Remote-control security contract: this app's redirect, replay and ticket behaviour.

The app's one outbound call is the local LLM hub client, which fetches a settings-supplied URL through
`safe_outbound.fetch`, so the redirect control is exercised against that same function. The app serves
no webhook route and no WebSocket, so the replay and ticket controls carry reasoned exemptions below.
Contract: docs/ratchets/safety/security-ratchet.md ("Safe remote control"); the checks: fleet_ratchets.security_contract.
"""

from __future__ import annotations

from fleet_ratchets.security_contract import assert_redirect_to_metadata_refused

from src.safe_outbound import OutboundRefused
from src.translation import llm_client

# security-contract-exempt: replay: the app serves no webhook route; it is a local Streamlit UI and calls out only to the LLM hub.
# security-contract-exempt: ticket: the app opens no WebSocket and mints no ticket; Streamlit's own session socket is framework-owned and carries no app credential.


def test_a_redirect_to_the_metadata_address_is_refused() -> None:
    # The hub client's own fetch, with loopback allowed exactly as `LocalHubClient.complete` allows it.
    assert_redirect_to_metadata_refused(
        lambda url: llm_client.fetch(url, allow_loopback=True),
        refused=OutboundRefused,
    )
