import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from llm_gateway.formats.responses import break_down
from tests.support.codex import completed

pytestmark = pytest.mark.property

counts = st.integers(0, 1000) | st.integers(0, 2**63 - 1)
reported = counts | st.none() | st.booleans() | st.integers(max_value=-1) | st.text(max_size=3)


def some_of(**fields):
    return st.fixed_dictionaries({}, optional=fields)


def input_tokens_of(usage):
    answer = completed("r1", usage=usage)["response"]
    tokens = break_down({}, answer, output_confirmed=True).tokens
    return (
        tokens.input_tokens,
        tokens.cache_read_tokens,
        tokens.cache_write_5m_tokens,
        tokens.cache_write_1h_tokens,
    )


@settings(max_examples=3000, deadline=None)
@given(
    st.fixed_dictionaries(
        {"input_tokens": counts},
        optional={
            "input_tokens_details": st.none()
            | some_of(
                cached_tokens=reported,
                cache_write_tokens=reported,
                cache_write_tokens_details=st.none() | some_of(ttl_12h_tokens=reported),
            )
        },
    )
)
@example(
    {
        "input_tokens": 100,
        "input_tokens_details": {"cache_write_tokens_details": {"ttl_12h_tokens": 30}},
    }
)
def test_the_saved_input_categories_add_up_to_the_reported_total(usage):
    categories = [count for count in input_tokens_of(usage) if count is not None]
    assert all(count >= 0 for count in categories)
    assert not categories or sum(categories) == usage["input_tokens"]


@settings(max_examples=1000, deadline=None)
@given(uncached=counts, read=counts, short_lived=counts, long_lived=counts)
def test_consistent_input_counts_are_saved_as_reported(uncached, read, short_lived, long_lived):
    total = uncached + read + short_lived + long_lived
    if total >= 2**63:
        return
    details = {
        "cached_tokens": read,
        "cache_write_tokens": short_lived + long_lived,
        "cache_write_tokens_details": {"ttl_12h_tokens": long_lived},
    }
    usage = {"input_tokens": total, "input_tokens_details": details}
    assert input_tokens_of(usage) == (uncached, read, short_lived, long_lived)
