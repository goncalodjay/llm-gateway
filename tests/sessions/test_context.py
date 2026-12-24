import time

import pytest

from llm_gateway.formats.anthropic import read_conversation
from llm_gateway.sessions.context import context_of


@pytest.mark.parametrize(
    "request_body",
    [
        {"messages": [{"role": "user", "content": "<command-name>" * 20_000}]},
        {"messages": [{"role": "user", "content": "<bash-input>" * 20_000}]},
        {"messages": [{"role": "user", "content": "<system-reminder>" * 20_000}]},
        {"messages": [], "system": f"Working directory: x{' ' * 100_000}y"},
    ],
    ids=["commands", "shell", "reminders", "spaces"],
)
def test_no_text_can_block_the_gateway_while_it_is_grouped(request_body):
    started = time.monotonic()
    context_of("claude", {}, read_conversation(request_body))
    assert time.monotonic() - started < 2
