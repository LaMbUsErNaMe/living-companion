"""A small deterministic life engine, separate from personality and wording."""
from copy import deepcopy
from datetime import datetime
import json
import re
from zoneinfo import ZoneInfo

from .config import ROOT

PERSONA = json.loads((ROOT / "knowledge/persona.json").read_text(encoding="utf-8"))
STORIES = json.loads((ROOT / "knowledge/stories.json").read_text(encoding="utf-8"))
DEFAULT_STYLE = {"detail":0.5, "initiative":0.45, "warmth":0.65}
LIMITS = {"detail":(0.2,0.8), "initiative":(0.15,0.75), "warmth":(0.4,0.85)}
TOPICS = {"книги":("книг","чита","роман"), "фотография":("фото","сним","плён"), "музыка":("музык","песн","концерт"), "город":("город","прогул","хельсин")}


def local_date():
    return datetime.now(ZoneInfo(PERSONA["timezone"])).date()


def initial_state():
    return {"style":deepcopy(DEFAULT_STYLE), "topics":{k:0.5 for k in TOPICS},
            "mood":{"valence":0.25,"energy":0.65}, "day":0,
            "last_date":local_date().isoformat(), "turns":0, "story_index":-1}


def clamp(value, lower, upper):
    return round(max(lower,min(upper,value)), 3)


def mood_view(state):
    mood = state["mood"]
    if mood["energy"] < 0.4:
        return {**mood,"label":"Тихий вечер","description":"Чуть устала. Говорит спокойнее и короче."}
    if mood["valence"] < 0.12:
        return {**mood,"label":"Задумчивая","description":"Что-то задело. Меньше шуток, больше внимания."}
    if mood["valence"] > 0.5:
        return {**mood,"label":"Воодушевлённая","description":"Хочется делиться хорошим и строить планы."}
    return {**mood,"label":"В своём ритме","description":"Спокойная, любопытная и открытая разговору."}


def change_mood(state, dv, de, reason, source=None):
    before = deepcopy(state["mood"])
    state["mood"] = {"valence":clamp(before["valence"]+dv,-0.8,0.8), "energy":clamp(before["energy"]+de,0.2,0.9)}
    return {"kind":"mood","title":reason,"payload":{"before":before,"after":deepcopy(state["mood"]),"source":source}}


def advance_day(state, manual=False, today=None):
    """Advance missed days once, in order; demo stepping does not alter OS time."""
    today = today or local_date()
    days = 1 if manual else max(0,(today-datetime.fromisoformat(state["last_date"]).date()).days)
    if state["story_index"] < 0:
        days = max(days,1)
    events = []
    for _ in range(min(days,7)):
        first = state["story_index"] < 0
        if not first:
            state["day"] += 1
            events.append(change_mood(state,(0.25-state["mood"]["valence"])*0.25,(0.65-state["mood"]["energy"])*0.35,"Новый день: настроение немного возвращается к обычному"))
        index = state["story_index"] + 1
        if index < len(STORIES):
            state["story_index"] = index
            story = deepcopy(STORIES[index])
            events.append({"kind":"story","title":story["title"],"payload":{**story,"day":state["day"],"fiction":True,"demo_step":manual}})
            events.append(change_mood(state,story["valence"],story["energy"],story["title"],story["id"]))
    state["last_date"] = today.isoformat()
    return events


def style_change(state, key, delta, reason, source=None):
    before = state["style"][key]
    state["style"][key] = clamp(before+delta,*LIMITS[key])
    return {"kind":"adaptation","title":reason,"payload":{"parameter":key,"before":before,"after":state["style"][key],"source":source}}


def observe(state, text, mid):
    """Only explicit signals, not guessed personality or medical conclusions."""
    low = text.casefold()
    state["turns"] += 1
    events = []
    for pattern,key,delta,label in [
        (r"покороче|короче|кратко|без длинных", "detail",-.15,"Просьба отвечать короче"),
        (r"подробнее|развёрнуто|больше деталей", "detail",.15,"Просьба добавить подробностей"),
        (r"меньше вопросов|не задавай вопрос|без вопросов", "initiative",-.15,"Просьба о меньшей инициативе"),
        (r"предлагай темы|больше инициативы|спрашивай чаще", "initiative",.15,"Просьба предлагать темы чаще")]:
        if re.search(pattern,low):
            events.append(style_change(state,key,delta,label,mid))
    if re.search(r"мне грустно|мне плохо|тяжёлый день|тяжелый день|устал|тревож",low):
        events.append(change_mood(state,-.12,-.04,"В разговоре прозвучала усталость или грусть — Мира стала тише",mid))
    elif re.search(r"я рад|ура\b|получилось|счастлив|отличный день",low):
        events.append(change_mood(state,.1,.03,"В разговоре появилась хорошая новость",mid))
    for topic,stems in TOPICS.items():
        if any(stem in low for stem in stems):
            before = state["topics"][topic]
            negative = bool(re.search(r"не (?:люблю|нравится|хочу).*?(?:"+"|".join(stems)+")",low))
            state["topics"][topic] = clamp(before+(-.1 if negative else .05),.2,.9)
            events.append({"kind":"adaptation","title":f"Интерес к теме «{topic}» {'снижен' if negative else 'замечен'}","payload":{"parameter":topic,"before":before,"after":state["topics"][topic],"source":mid}})
    return events


def feedback_change(state, action, mid, topics=()):
    if action == "shorter":
        return [style_change(state,"detail",-.15,"Обратная связь: короче",mid)]
    if action == "more":
        return [style_change(state,"detail",.15,"Обратная связь: подробнее",mid)]
    if action == "less_questions":
        return [style_change(state,"initiative",-.15,"Обратная связь: меньше вопросов",mid)]
    events = [style_change(state,"warmth",.03,"Обратная связь: такой ответ подходит",mid)]
    for topic in set(topics) & set(TOPICS):
        before = state["topics"][topic]
        state["topics"][topic] = clamp(before+.08,.2,.9)
        events.append({"kind":"adaptation","title":f"Поддержана тема «{topic}»","payload":{"parameter":topic,"before":before,"after":state["topics"][topic],"source":mid}})
    return events


def extract_memories(text):
    """Conservative, inspectable extraction. No LLM inference about the user."""
    candidates = []
    patterns = [
        (r"(?:меня зовут|моё имя|мое имя)\s+([^.!?\n,]{1,60})","имя"),
        (r"я живу\s+(?:в|на)\s+([^.!?\n,]{1,100})","город"),
        (r"я (?:люблю|увлекаюсь)\s+([^.!?\n]{1,160})","интерес"),
        (r"(?:запомни, пожалуйста|запомни)\s*[: ,]\s*([^\n]{1,240})","заметка")]
    # Do not mistake "Помнишь, как меня зовут?" for a new name. Only an
    # assertion at the start of a sentence (optionally after hello) qualifies.
    for sentence in re.split(r"(?<=[.!?])\s+|\n+",text):
        if "?" in sentence:
            continue
        sentence = re.sub(r"^\s*привет[, ]+","",sentence,flags=re.IGNORECASE).strip()
        for pattern,key in patterns:
            match = re.match(pattern,sentence,re.IGNORECASE)
            if match:
                value = match.group(1).strip(" ,:;\"«».")
                if value and not re.search(r"парол|токен|api.?key|паспорт|номер карт",value,re.IGNORECASE):
                    candidates.append((key,value,match.group(0)))
    return candidates


def greeting(state, returning=False):
    story = STORIES[max(0,state["story_index"])]
    opening = "Рада продолжить наш разговор." if returning else "Привет, я Мира. Чиню старые книги, снимаю город на плёнку и иногда слишком долго выбираю чашку для кофе."
    return f"{opening}\n\n{story['text']}\n\nКак проходит твой день?"
