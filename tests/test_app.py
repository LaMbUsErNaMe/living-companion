import asyncio
from contextlib import aclosing
from copy import deepcopy

import httpx
import pytest

from companion.app import create_app
from companion.config import Settings
from companion.harness import Reply
from companion.life import DEFAULT_STYLE
from companion.provider import GenerationError


class FastProvider:
    async def generate(self,state,context,news,history):
        return Reply(reply="Я помню сказанное.",memory_ids=[m["id"] for m in context["memories"]],news_ids=[]), {"provider":"demo","model":"test"}


class BrokenProvider:
    async def generate(self,*args):
        raise GenerationError("Модель недоступна. Сообщение сохранено.")


class BlockingProvider:
    def __init__(self):
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def generate(self,*args):
        self.started.set()
        await self.release.wait()
        return Reply(reply="Готово.",memory_ids=[],news_ids=[]), {"provider":"demo"}


async def setup(tmp_path,provider=None):
    app = create_app(Settings(mode="demo",data_dir=tmp_path),provider or FastProvider())
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://testserver")
    initial = (await client.get("/api/bootstrap")).json()
    client.headers["X-CSRF-Token"] = initial["csrf"]
    cid = (await client.post("/api/chats")).json()["id"]
    return app,client,cid


async def send(client,cid,text="Меня зовут Саша.",rid="request-001"):
    response = await client.post(f"/api/chats/{cid}/messages",json={"content":text,"request_id":rid})
    assert response.status_code == 202,response.text
    await asyncio.sleep(.02)
    return response.json()["id"]


async def test_memory_persists_across_chats_and_restart(tmp_path):
    app,client,cid = await setup(tmp_path)
    await send(client,cid,"Меня зовут Саша. Я живу в Казани.")
    next_chat = (await client.post("/api/chats")).json()["id"]
    await send(client,next_chat,"Что ты помнишь обо мне?")
    messages = (await client.get(f"/api/chats/{next_chat}")).json()["messages"]
    assert len(messages[-1]["meta"]["trace"]["memory_ids"]) == 2
    await send(client,next_chat,"Помнишь, как меня зовут и что я люблю?","request-002")
    messages = (await client.get(f"/api/chats/{next_chat}")).json()["messages"]
    assert "Тебя зовут Саша" in messages[-1]["content"]
    cookie = client.cookies.get("companion_profile")
    await client.aclose()
    restarted = create_app(Settings(mode="demo",data_dir=tmp_path),FastProvider())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=restarted),base_url="http://testserver",cookies={"companion_profile":cookie}) as c:
        result = (await c.get("/api/bootstrap")).json()
        assert {m["value"] for m in result["memories"]} == {"Саша","Казани"}
        assert len(result["chats"]) == 2


async def test_failure_retry_and_duplicate_do_not_reapply_signals(tmp_path):
    app,client,cid = await setup(tmp_path,BrokenProvider())
    async with aclosing(client):
        mid = await send(client,cid,"Покороче. Меня зовут Саша.")
        same = await send(client,cid,"Покороче. Меня зовут Саша.")
        assert same == mid
        messages = (await client.get(f"/api/chats/{cid}")).json()["messages"]
        assert len(messages) == 2 and messages[-1]["status"] == "error"
        assert (await client.post(f"/api/messages/{mid}/retry")).status_code == 202
        await asyncio.sleep(.02)
        state = (await client.get("/api/state")).json()
        assert state["state"]["style"]["detail"] == .35
        assert len(state["memories"]) == 1


async def test_feedback_deduplicates_and_reset_preserves_memory_persona(tmp_path):
    app,client,cid = await setup(tmp_path)
    async with aclosing(client):
        await send(client,cid)
        result = (await client.get(f"/api/chats/{cid}")).json()
        mid = result["messages"][-1]["id"]
        for _ in range(2):
            assert (await client.post(f"/api/messages/{mid}/feedback",json={"action":"shorter"})).status_code == 200
        state = (await client.get("/api/state")).json()
        assert state["state"]["style"]["detail"] == .35
        result = (await client.post("/api/adaptation/reset")).json()
        assert result["state"]["style"] == DEFAULT_STYLE
        assert result["memories"] == state["memories"]
        assert result["persona"] == state["persona"]
        assert result["state"]["mood"] == state["state"]["mood"]


async def test_profile_isolation_and_csrf(tmp_path):
    app,client,cid = await setup(tmp_path)
    async with aclosing(client):
        await send(client,cid)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://testserver") as stranger:
            boot = (await stranger.get("/api/bootstrap")).json()
            assert not boot["memories"]
            assert (await stranger.get(f"/api/chats/{cid}")).status_code == 404
            assert (await stranger.post("/api/chats")).status_code == 403
            stranger.headers["X-CSRF-Token"] = boot["csrf"]
            assert (await stranger.post("/api/chats",headers={"Origin":"https://attacker.example"})).status_code == 403
        memory = (await client.get("/api/state")).json()["memories"][0]
        assert (await client.delete(f"/api/memories/{memory['id']}")).status_code == 200
        assert not (await client.get("/api/state")).json()["memories"]


async def test_active_generation_survives_chat_switch_and_blocks_conflicting_mutation(tmp_path):
    provider = BlockingProvider()
    app,client,cid = await setup(tmp_path,provider)
    async with aclosing(client):
        await send(client,cid)
        await provider.started.wait()
        new_cid = (await client.post("/api/chats")).json()["id"]
        assert (await client.get(f"/api/chats/{new_cid}")).json()["pending"]["chat"] == cid
        assert (await client.post("/api/adaptation/reset")).status_code == 409
        assert (await client.post("/api/life/advance")).status_code == 409
        assert (await client.post("/api/model/stop")).status_code == 409
        provider.release.set()
        await asyncio.sleep(.02)
        assert (await client.get(f"/api/chats/{cid}")).json()["messages"][-1]["content"] == "Готово."


async def test_news_outage_retains_cache(tmp_path):
    app,client,cid = await setup(tmp_path)
    async with aclosing(client):
        app.state.news.cache = {"items":[{"id":"cached","title":"Previous news"}],"fetched_at":"2026-12-01T10:00:00+00:00","status":"live"}
        app.state.news.settings.news_url = "http://127.0.0.1:1/unreachable"
        response = await client.post("/api/news/refresh")
        assert response.json()["status"] == "cached"
        assert response.json()["items"][0]["id"] == "cached"
        assert len((await client.get(f"/api/chats/{cid}")).json()["messages"]) == 1


async def test_memory_correction_replaces_fts_record(tmp_path):
    app,client,cid = await setup(tmp_path)
    async with aclosing(client):
        await send(client,cid,"Я живу в Казани.")
        await send(client,cid,"Я живу в Самаре.","request-002")
        profile_id = client.cookies.get("companion_profile")
        assert app.state.store.search_memories(profile_id,'"Казани"*') == []
        assert len(app.state.store.search_memories(profile_id,'"Самаре"*')) == 1


async def test_selected_news_survives_failure_and_feed_replacement(tmp_path):
    class OnceBroken:
        calls = 0
        async def generate(self,state,context,news,history):
            self.calls += 1
            if self.calls == 1:
                raise GenerationError("Temporary failure")
            assert news[0]["title"] == "Original article"
            return Reply(reply="Обсуждаем сохранённую публикацию.",memory_ids=[],news_ids=[news[0]["id"]]),{"provider":"test"}
    app,client,cid = await setup(tmp_path,OnceBroken())
    async with aclosing(client):
        article = {"id":"original","title":"Original article","url":"https://www.hel.fi/en/news/example","sample":False}
        app.state.news.cache = {"items":[article],"fetched_at":"2026-12-01T10:00:00+00:00"}
        response = await client.post(f"/api/chats/{cid}/messages",json={"content":"Обсудим это","request_id":"news-test-001","news_id":"original"})
        assert response.status_code == 202
        await asyncio.sleep(.02)
        app.state.news.cache["items"] = []
        assert (await client.post(f"/api/messages/{response.json()['id']}/retry")).status_code == 202
        await asyncio.sleep(.02)
        messages = (await client.get(f"/api/chats/{cid}")).json()["messages"]
        assert messages[-1]["meta"]["sources"] == [article]


def test_restart_recovers_pending_without_losing_source_snapshot(tmp_path):
    from companion.store import Store
    from companion.life import initial_state
    store = Store(tmp_path/"recovery.sqlite3")
    pid = store.create_profile(initial_state())["id"]
    cid = store.new_chat(pid,"Привет",{})
    snapshot = [{"id":"news-1","title":"Article"}]
    mid = store.add_user(cid,"Обсудим","recovery-001",{"news_ids":["news-1"],"news_snapshot":snapshot})
    recovered = Store(store.path).message(mid,pid)
    assert recovered["status"] == "error"
    assert recovered["meta"]["news_snapshot"] == snapshot
    assert "перезапущен" in recovered["meta"]["error"]
