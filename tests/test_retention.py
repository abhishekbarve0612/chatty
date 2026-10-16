from datetime import timedelta

from chatty.retention import SessionStats, retention_for


def test_quick_hello_fades_fast():
    r = retention_for(
        SessionStats(exchanges=3, user_words=20, delicate_messages=0, pauses=0), max_hours=72
    )
    assert r.tier == "light" and r.window == timedelta(hours=3)


def test_long_heartfelt_talk_lingers():
    r = retention_for(
        SessionStats(exchanges=35, user_words=2000, delicate_messages=4, pauses=3), max_hours=72
    )
    assert r.tier == "deep" and r.window == timedelta(hours=72)


def test_long_but_light_chat_is_in_between():
    r = retention_for(
        SessionStats(exchanges=30, user_words=900, delicate_messages=0, pauses=0), max_hours=72
    )
    assert r.tier == "medium"


def test_window_never_exceeds_configured_maximum():
    r = retention_for(
        SessionStats(exchanges=35, user_words=2000, delicate_messages=4, pauses=3), max_hours=12
    )
    assert r.window == timedelta(hours=12)
