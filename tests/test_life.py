from copy import deepcopy
from datetime import timedelta

from companion.life import DEFAULT_STYLE, LIMITS, STORIES, advance_day, extract_memories, feedback_change, initial_state, local_date, observe


def test_story_progression_is_ordered_and_idempotent():
    state = initial_state()
    first = advance_day(state)
    assert [e["payload"]["id"] for e in first if e["kind"] == "story"] == ["exhibition-0"]
    assert advance_day(state) == []
    titles = []
    for _ in range(10):
        titles += [e["title"] for e in advance_day(state,manual=True) if e["kind"] == "story"]
    assert titles == [story["title"] for story in STORIES[1:]]
    assert state["story_index"] == len(STORIES)-1


def test_absence_advances_life_once_with_causal_mood():
    state = initial_state()
    advance_day(state)
    events = advance_day(state,today=local_date()+timedelta(days=2))
    stories = [e for e in events if e["kind"] == "story"]
    assert [e["payload"]["id"] for e in stories] == ["exhibition-1","exhibition-2"]
    mood = [e for e in events if e["kind"] == "mood" and e["payload"]["source"]]
    assert mood[0]["payload"]["after"]["valence"] < mood[0]["payload"]["before"]["valence"]
    assert mood[1]["payload"]["after"]["valence"] > mood[1]["payload"]["before"]["valence"]
    assert advance_day(state,today=local_date()+timedelta(days=2)) == []


def test_feedback_is_bounded_and_personality_is_not_state():
    state = initial_state()
    for _ in range(50):
        feedback_change(state,"shorter",1)
        feedback_change(state,"less_questions",2)
        feedback_change(state,"like",3,["музыка"])
    assert state["style"] == {"detail":.2,"initiative":.15,"warmth":.85}
    assert state["topics"]["музыка"] == .9
    assert "persona" not in state


def test_conversation_signals_are_audited():
    state = initial_state()
    events = observe(state,"Мне грустно. Отвечай покороче, пожалуйста. Я люблю музыку.",42)
    assert state["style"]["detail"] == .35
    assert state["mood"]["valence"] == .13
    assert state["topics"]["музыка"] == .55
    assert all(e["payload"]["source"] == 42 for e in events)


def test_explicit_memory_does_not_infer_facts_or_keep_secrets():
    assert extract_memories("Помнишь, как меня зовут и что я люблю? И как идут дела у Льва?") == []
    assert extract_memories("Ты помнишь, что я живу в Казани?") == []
    assert extract_memories("Мой друг живёт в Омске. Наверное, мне бы там понравилось.") == []
    assert extract_memories("Запомни: пароль от почты abc123") == []
    assert extract_memories("Меня зовут Саша. Я живу в Казани.") == [("имя","Саша","Меня зовут Саша"),("город","Казани","Я живу в Казани")]
