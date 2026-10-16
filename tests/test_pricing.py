import pytest

from chatty.pricing import UsagePart, price


def test_opus_turn_with_cache_is_priced_per_token_kind():
    cost = price(
        (
            UsagePart(
                "claude-opus-5-5",
                input_tokens=1_000,
                cache_write_tokens=2_000,
                cache_read_tokens=10_000,
                output_tokens=500,
            ),
        )
    )
    assert cost.status == "exact"
    # 1k*$4 + 2k*$5 + 10k*$0.20 + 0.5k*$20, per million
    assert cost.parts_usd == {
        "input": 0.004,
        "cache_write": 0.01,
        "cache_read": 0.002,
        "output": 0.01,
    }
    assert cost.usd == pytest.approx(0.026)
    # Without caching all 13k prompt tokens would be billed at $4.
    assert cost.uncached_usd == pytest.approx(0.052 + 0.01)


def test_fallback_turn_prices_each_model_separately():
    cost = price(
        (
            UsagePart("claude-opus-5-5", input_tokens=1_000, output_tokens=0),
            UsagePart("claude-opus-5", input_tokens=1_000, output_tokens=100),
        )
    )
    assert cost.usd == pytest.approx(0.004 + 0.005 + 0.0025)
    assert cost.model == "claude-opus-5"


def test_stopped_turn_is_a_lower_bound():
    cost = price((UsagePart("claude-haiku-5-5", input_tokens=4_000),))
    assert cost.status == "partial"
    assert cost.usd == pytest.approx(0.0004)
    assert cost.output_tokens is None


def test_haiku_long_prompts_use_the_higher_rate():
    short = price((UsagePart("claude-haiku-5-5", input_tokens=100_000, output_tokens=0),))
    long = price((UsagePart("claude-haiku-5-5", input_tokens=100_001, output_tokens=0),))
    assert short.usd == pytest.approx(0.01)
    assert long.usd == pytest.approx(100_001 * 0.5 / 1e6)


def test_unknown_model_and_missing_usage_are_not_zero():
    assert price((UsagePart("some-new-model", input_tokens=10, output_tokens=1),)).usd is None
    assert price(()).status == "unknown" and price(()).usd is None


def test_demo_turns_are_free_but_keep_token_counts():
    cost = price((UsagePart("fake", input_tokens=300, output_tokens=20),), demo=True)
    assert cost.status == "demo" and cost.usd == 0.0 and cost.input_tokens == 300
