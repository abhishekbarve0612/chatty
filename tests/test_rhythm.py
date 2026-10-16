from chatty.personas import PERSONAS
from chatty.rhythm import analyse_turn

MIRA = PERSONAS["mira"]
SAM = PERSONAS["sam"]


def test_casual_message_has_no_pause_invitation():
    s = analyse_turn("just got back from the market, bought way too many mangoes", [], [], MIRA)
    assert not s.delicate and not s.crisis
    assert not any("pause" in h for h in s.hints)


def test_emotional_or_awkward_message_invites_a_pause():
    for msg in [
        "my grandmother passed away last night",
        "this is a weird question but do you ever feel lonely",
        "I think I'm going to propose to her next week!",
    ]:
        s = analyse_turn(msg, [], [], MIRA)
        assert s.delicate, msg
        assert any("<pause>" in h for h in s.hints)


def test_crisis_language_gets_careful_guidance():
    s = analyse_turn("honestly I want to die", [], [], MIRA)
    assert s.crisis
    assert any("crisis line" in h for h in s.hints)


def test_two_questions_in_a_row_suggests_reacting():
    s = analyse_turn("it was fine", ["how was it?", "did you like it?"], [False, False], MIRA)
    assert any("question twice" in h for h in s.hints)


def test_closer_suggests_reaction():
    s = analyse_turn("ok gn", [], [], MIRA)
    assert any("closer" in h for h in s.hints)


def test_pause_budget_depends_on_personality():
    flags = [True, True, False, False]
    casual = "we should get pizza on friday with everyone from work"
    assert any("paused a lot" in h for h in analyse_turn(casual, [], flags, MIRA).hints)
    assert not any("paused a lot" in h for h in analyse_turn(casual, [], flags, SAM).hints)
