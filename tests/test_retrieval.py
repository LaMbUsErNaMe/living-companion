from companion.life import initial_state
from companion.retrieval import Retriever
from companion.store import Store


def test_fts_retrieves_old_explicit_note_and_preserves_identity(tmp_path):
    store = Store(tmp_path / "test.db")
    pid = store.create_profile(initial_state())["id"]
    store.remember(pid,"имя","Саша",1,"Меня зовут Саша")
    store.remember(pid,"заметка","мой телескоп называется Сатурн",2,"Запомни: мой телескоп называется Сатурн")
    for i in range(12):
        store.remember(pid,"заметка",f"другая заметка {i}",i+3,f"Запомни: другая заметка {i}")
    result = Retriever(store).retrieve(pid,"Что я говорил про телескоп?")
    assert any("телескоп" in m["value"] for m in result["memories"])
    assert any(m["value"] == "Саша" for m in result["memories"])
    assert len(result["memories"]) <= 8


def test_explicit_graph_expands_friend_in_russian_case(tmp_path):
    store = Store(tmp_path / "test.db")
    pid = store.create_profile(initial_state())["id"]
    result = Retriever(store).retrieve(pid,"Расскажи про Элину")
    assert any("Элина" in fact for fact in result["graph_facts"])
