"""One-process local service. All profile writes are serialized before inference."""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime
import json
import secrets
from typing import Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .config import ROOT, Settings
from .harness import factual_recall
from .life import DEFAULT_STYLE, PERSONA, TOPICS, advance_day, extract_memories, feedback_change, greeting, initial_state, mood_view, observe
from .news import NewsService
from .provider import DemoProvider, GenerationError, LlamaProvider
from .retrieval import Retriever
from .runtime import ModelRuntime
from .store import Store, now


class MessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1,max_length=2000)
    request_id: str = Field(min_length=8,max_length=80,pattern=r"^[a-zA-Z0-9_-]+$")
    news_id: str | None = Field(default=None,max_length=80)


class FeedbackInput(BaseModel):
    action: Literal["like","shorter","more","less_questions"]


def create_app(settings=None,provider=None):
    settings = settings or Settings()
    store = Store(settings.data_dir / "companion.sqlite3")
    retriever = Retriever(store)
    news = NewsService(settings)
    runtime = ModelRuntime(settings)
    provider = provider or (DemoProvider() if settings.mode == "demo" else LlamaProvider(settings))
    tasks = set()
    locks = {}
    model_slot = asyncio.Semaphore(1)

    def spawn(coroutine):
        task = asyncio.create_task(coroutine)
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    @asynccontextmanager
    async def lifespan(app):
        yield
        for task in list(tasks):
            task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        await runtime.stop()

    app = FastAPI(title="Lumo · Мира",version="0.1.0",lifespan=lifespan)
    app.state.store,app.state.news,app.state.runtime = store,news,runtime
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["127.0.0.1","localhost","testserver"])

    @app.middleware("http")
    async def profile_middleware(request,call_next):
        if request.url.path.startswith("/api/"):
            pid = request.cookies.get("companion_profile","")
            profile = store.profile(pid) if len(pid) == 32 else None
            created = not profile
            if created:
                profile = store.create_profile(initial_state())
            request.state.profile = profile
            if request.method not in {"GET","HEAD","OPTIONS"}:
                origin = request.headers.get("origin")
                origin_ok = not origin or origin == str(request.base_url).rstrip("/")
                if not origin_ok or not secrets.compare_digest(request.headers.get("x-csrf-token",""),profile["csrf"]):
                    return JSONResponse({"detail":"Обновите страницу: проверка сессии не пройдена."},403)
            response = await call_next(request)
            if created:
                response.set_cookie("companion_profile",profile["id"],httponly=True,samesite="strict",max_age=60*60*24*365,secure=request.url.scheme == "https")
            response.headers["Cache-Control"] = "no-store"
        else:
            response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    def pid(request):
        return request.state.profile["id"]

    def lock_for(profile_id):
        return locks.setdefault(profile_id,asyncio.Lock())

    def idle(profile_id):
        if store.pending(profile_id):
            raise HTTPException(409,"Мира ещё отвечает. Дождитесь ответа перед изменением памяти или настроек.")

    def own_chat(cid,profile_id):
        chat = store.chat(cid,profile_id)
        if not chat:
            raise HTTPException(404,"Разговор не найден")
        return chat

    def tick(profile_id):
        state = store.profile(profile_id)["state"]
        if not store.pending(profile_id):
            events = advance_day(state)
            store.save_state(profile_id,state,events)
        return state

    def snapshot(profile_id):
        state = store.profile(profile_id)["state"]
        return {"persona":PERSONA,"state":state,"mood":mood_view(state),"chats":store.chats(profile_id),"memories":store.memories(profile_id),"events":store.events(profile_id),"news":news.snapshot(),"pending":store.pending(profile_id),"city_time":datetime.now(ZoneInfo(PERSONA["timezone"])).strftime("%H:%M"),"mode":settings.mode}

    @app.get("/api/bootstrap")
    async def bootstrap(request:Request):
        profile_id = pid(request)
        async with lock_for(profile_id):
            tick(profile_id)
        return {**snapshot(profile_id),"csrf":request.state.profile["csrf"],"model":await runtime.status()}

    @app.get("/api/state")
    async def get_state(request:Request):
        async with lock_for(pid(request)):
            tick(pid(request))
        return snapshot(pid(request))

    @app.post("/api/chats",status_code=201)
    async def new_chat(request:Request):
        profile_id = pid(request)
        async with lock_for(profile_id):
            state = tick(profile_id)
            chat_id = store.new_chat(profile_id,greeting(state,bool(store.chats(profile_id))),{"provider":"greeting","fiction":True,"story_ids":[state["story_index"]]})
        return {"id":chat_id}

    @app.get("/api/chats/{cid}")
    async def get_chat(cid:str,request:Request):
        chat = own_chat(cid,pid(request))
        return {**chat,"messages":store.messages(cid),"pending":store.pending(pid(request))}

    async def generate(profile_id,cid,mid):
        original = store.message(mid,profile_id)
        meta = original["meta"]
        try:
            async with model_slot:
                meta = {**meta,"phase":"generating","generation_started":now()}
                store.update_message(mid,"pending",meta)
                state = store.profile(profile_id)["state"]
                context = retriever.retrieve(profile_id,original["content"])
                # The selected article survives feed updates, restarts and retries.
                selected_news = meta.get("news_snapshot")
                if selected_news is None:
                    selected_news = [n for n in news.snapshot()["items"] if n["id"] in meta.get("news_ids",[])]
                history = [m for m in store.messages(cid) if m["id"] <= mid and (m["status"] == "done" or m["id"] == mid)]
                reply = factual_recall(original["content"],context) if not selected_news else None
                if reply:
                    audit = {"provider":"memory","model":"Проверенные факты из памяти","repairs":0,"finish_reason":"stop","usage":{}}
                else:
                    reply,audit = await provider.generate(state,context,selected_news,history)
                sources = [n for n in selected_news if n["id"] in reply.news_ids]
                topics = [topic for topic,stems in TOPICS.items() if any(s in (original["content"]+reply.reply).casefold() for s in stems)]
                trace = {"memory_ids":reply.memory_ids,"retrieved_memory_ids":[m["id"] for m in context["memories"]],"story_ids":[e["payload"]["id"] for e in context["stories"]],"graph_facts":context["graph_facts"],"method":context["method"],"style":deepcopy(state["style"]),"mood":mood_view(state)}
                store.finish(mid,cid,reply.reply,{**audit,"in_reply_to":mid,"sources":sources,"trace":trace,"topics":topics,"fiction":not bool(sources)})
        except asyncio.CancelledError:
            store.update_message(mid,"error",{**meta,"error":"Сервер остановлен. Сообщение сохранено; ответ можно повторить."})
            raise
        except GenerationError as exc:
            store.update_message(mid,"error",{**meta,"error":str(exc)})
        except Exception:
            # Never include paths, raw provider payloads, or credentials in browser errors.
            store.update_message(mid,"error",{**meta,"error":"Не удалось подготовить ответ. Сообщение сохранено; можно повторить."})

    @app.post("/api/chats/{cid}/messages",status_code=202)
    async def send(cid:str,body:MessageInput,request:Request):
        profile_id = pid(request)
        own_chat(cid,profile_id)
        content = body.content.strip()
        if not content:
            raise HTTPException(422,"Введите сообщение")
        async with lock_for(profile_id):
            existing = store.find_request(cid,body.request_id)
            if existing:
                original = store.message(existing,profile_id)
                if original["content"] != content:
                    raise HTTPException(409,"Этот идентификатор уже использован для другого сообщения")
                return {"id":existing,"duplicate":True}
            idle(profile_id)
            items = news.snapshot()["items"]
            news_ids = []
            if body.news_id:
                if body.news_id not in {n["id"] for n in items}:
                    raise HTTPException(422,"Эта новость больше не в ленте. Обновите список.")
                news_ids = [body.news_id]
            elif any(s in content.casefold() for s in ("новост","финляндии сегодня","хельсинки сегодня")):
                news_ids = [n["id"] for n in items[:1]]
            mid = store.add_user(cid,content,body.request_id,{"phase":"queued","news_ids":news_ids,"news_snapshot":[n for n in items if n["id"] in news_ids]})
            state = store.profile(profile_id)["state"]
            events = observe(state,content,mid)
            for key,value,quote in extract_memories(content):
                change = store.remember(profile_id,key,value,mid,quote)
                if change:
                    events.append({"kind":"memory","title":f"Сохранён факт: {key}","payload":change})
            store.save_state(profile_id,state,events)
            spawn(generate(profile_id,cid,mid))
        return {"id":mid,"duplicate":False}

    @app.post("/api/messages/{mid}/retry",status_code=202)
    async def retry(mid:int,request:Request):
        profile_id = pid(request)
        async with lock_for(profile_id):
            idle(profile_id)
            message = store.message(mid,profile_id)
            if not message or message["role"] != "user" or message["status"] != "error":
                raise HTTPException(409,"Повторить можно только неудавшийся ответ")
            store.update_message(mid,"pending",{**message["meta"],"phase":"queued","retry_at":now(),"error":None})
            spawn(generate(profile_id,message["chat"],mid))
        return {"id":mid}

    @app.post("/api/messages/{mid}/feedback")
    async def feedback(mid:int,body:FeedbackInput,request:Request):
        profile_id = pid(request)
        async with lock_for(profile_id):
            idle(profile_id)
            message = store.message(mid,profile_id)
            if not message or message["role"] != "assistant" or message["meta"].get("provider") == "greeting":
                raise HTTPException(404,"Ответ не найден")
            if not store.add_feedback(mid,body.action):
                return {"duplicate":True}
            state = store.profile(profile_id)["state"]
            store.save_state(profile_id,state,feedback_change(state,body.action,mid,message["meta"].get("topics",[])))
        return {"duplicate":False}

    @app.post("/api/adaptation/reset")
    async def reset(request:Request):
        profile_id = pid(request)
        async with lock_for(profile_id):
            idle(profile_id)
            state = store.profile(profile_id)["state"]
            before = {"style":deepcopy(state["style"]),"topics":deepcopy(state["topics"])}
            state["style"] = deepcopy(DEFAULT_STYLE)
            state["topics"] = {key:.5 for key in TOPICS}
            store.save_state(profile_id,state,[{"kind":"adaptation","title":"Параметры общения сброшены","payload":{"before":before,"after":{"style":state["style"],"topics":state["topics"]}}}])
        return snapshot(profile_id)

    @app.delete("/api/memories/{mid}")
    async def forget(mid:int,request:Request):
        async with lock_for(pid(request)):
            idle(pid(request))
            if not store.forget(pid(request),mid):
                raise HTTPException(404,"Факт не найден")
        return {"ok":True}

    @app.post("/api/life/advance")
    async def next_day(request:Request):
        profile_id = pid(request)
        async with lock_for(profile_id):
            idle(profile_id)
            state = store.profile(profile_id)["state"]
            store.save_state(profile_id,state,advance_day(state,manual=True))
        return snapshot(profile_id)

    @app.post("/api/news/refresh")
    async def refresh_news(request:Request):
        return await news.refresh()

    @app.get("/api/model")
    async def model_status(request:Request):
        return await runtime.status()

    @app.post("/api/model/{action}")
    async def model_action(action:Literal["start","stop"],request:Request):
        if tasks:
            raise HTTPException(409,"Дождитесь завершения активных ответов")
        try:
            return await (runtime.start() if action == "start" else runtime.stop())
        except (ValueError,OSError) as exc:
            raise HTTPException(400,str(exc)) from exc

    @app.get("/api/export")
    async def export(request:Request):
        profile_id = pid(request)
        data = snapshot(profile_id)
        data["chats"] = [{**chat,"messages":store.messages(chat["id"])} for chat in data["chats"]]
        return Response(json.dumps(data,ensure_ascii=False,indent=2),media_type="application/json",headers={"Content-Disposition":"attachment; filename=mira-export.json"})

    @app.get("/")
    async def index():
        return FileResponse(ROOT / "static/index.html")

    @app.get("/health")
    async def health():
        return {"status":"ok","mode":settings.mode}

    app.mount("/static",StaticFiles(directory=ROOT / "static"),name="static")
    return app
