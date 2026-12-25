import pytest

from llm_gateway.config import OPENCODE_GO
from llm_gateway.proxy.routes import provider_address

GEMINI = "/models/gemini-4-argon:streamGenerateContent?alt=sse"


@pytest.mark.parametrize(
    ("upstream", "route", "address"),
    [
        (OPENCODE_GO, "/v1/chat/completions", f"{OPENCODE_GO}/chat/completions"),
        (OPENCODE_GO, "/models/v1?next=/v1", f"{OPENCODE_GO}/models/v1?next=/v1"),
        (OPENCODE_GO, "/v1beta/x", f"{OPENCODE_GO}/v1beta/x"),
        (OPENCODE_GO, GEMINI, f"https://opencode.ai/inference/go/google/v1beta{GEMINI}"),
        ("https://otro.example/v1", GEMINI, f"https://otro.example/v1{GEMINI}"),
        ("https://otro.example", "/v1/messages", "https://otro.example/v1/messages"),
    ],
)
def test_opencode_go_receives_each_protocol_where_it_accepts_it(upstream, route, address):
    assert provider_address(upstream, route) == address
