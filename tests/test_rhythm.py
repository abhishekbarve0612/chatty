from chatty.personas import PERSONAS
from chatty.rhythm import analyse_turn

CHUNG_MYUNG = PERSONAS["chung-myung"]
FRIEREN = PERSONAS["frieren"]


def test_casual_message_has_no_pause_invitation():
    s = analyse_turn(
        "just got back from the market, bought way too many mangoes", [], [], CHUNG_MYUNG
    )
    assert not s.delicate and not s.crisis
    assert not any("pause" in h for h in s.hints)


def test_emotional_or_awkward_message_invites_a_pause():
    for msg in [
        "my grandmother passed away last night",
        "this is a weird question but do you ever feel lonely",
        "I think I'm going to propose to her next week!",
    ]:
        s = analyse_turn(msg, [], [], CHUNG_MYUNG)
        assert s.delicate, msg
        assert any("<pause>" in h for h in s.hints)


def test_crisis_language_gets_careful_guidance():
    s = analyse_turn("honestly I want to die", [], [], CHUNG_MYUNG)
    assert s.crisis
    assert any("crisis line" in h for h in s.hints)


def test_two_questions_in_a_row_suggests_reacting():
    s = analyse_turn(
        "it was fine", ["how was it?", "did you like it?"], [False, False], CHUNG_MYUNG
    )
    assert any("question twice" in h for h in s.hints)


def test_closer_suggests_reaction():
    s = analyse_turn("ok gn", [], [], CHUNG_MYUNG)
    assert any("closer" in h for h in s.hints)


def test_pause_budget_depends_on_personality():
    flags = [True, True, False, False]
    casual = "we should get pizza on friday with everyone from work"
    assert any("paused a lot" in h for h in analyse_turn(casual, [], flags, CHUNG_MYUNG).hints)
    assert not any("paused a lot" in h for h in analyse_turn(casual, [], flags, FRIEREN).hints)
