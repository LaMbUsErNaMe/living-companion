import asyncio
import json
import re

import httpx

from .harness import Reply, build_prompt, reply_schema, validate_reply
from .life import STORIES, TOPICS


class GenerationError(Exception):
    pass


class LlamaProvider:
    def __init__(self,settings):
        self.settings = settings

    async def fit_context(self,client,messages):
        """Count with the loaded model's tokenizer, retaining the current turn."""
        while True:
            template = await client.post(self.settings.model_url+"/apply-template",json={"messages":messages,"chat_template_kwargs":{"enable_thinking":False}})
            template.raise_for_status()
            tokenized = await client.post(self.settings.model_url+"/tokenize",json={"content":template.json()["prompt"],"add_special":True})
            tokenized.raise_for_status()
            count = len(tokenized.json()["tokens"])
            if count <= 7000:
                return count
            if len(messages) <= 2:
                raise GenerationError("Контекст не помещается в окно модели. Сократите сообщение.")
            del messages[1]
            # Keep recent complete turns, not a leading orphaned answer.
            while len(messages) > 2 and messages[1]["role"] != "user":
                del messages[1]

    async def generate(self,state,context,news,history):
        messages = build_prompt(state,context,news,history)
        repairs = 0
        async with httpx.AsyncClient(timeout=self.settings.model_timeout,trust_env=False) as client:
            for attempt in range(2):
                try:
                    input_tokens = await self.fit_context(client,messages)
                    response = await client.post(self.settings.model_url+"/v1/chat/completions",json={
                        "model":self.settings.model_alias,"messages":messages,"temperature":.65,"top_p":.9,
                        "max_tokens":800,"stream":False,
                        "chat_template_kwargs":{"enable_thinking":False},
                        "response_format":{"type":"json_schema","json_schema":{"name":"companion_reply","strict":True,"schema":reply_schema(context,news)}}})
                    response.raise_for_status()
                    data = response.json()
                    choice = data["choices"][0]
                    reply = validate_reply(choice["message"]["content"],context,news,choice.get("finish_reason"))
                    return reply,{"provider":"llama","model":self.settings.model_alias,"usage":data.get("usage",{}),"input_tokens_preflight":input_tokens,"repairs":repairs,"finish_reason":choice.get("finish_reason")}
                except (httpx.HTTPError,OSError) as exc:
                    raise GenerationError("Модель недоступна или не успела ответить. Сообщение сохранено. Проверьте модель и нажмите «Повторить».") from exc
                except (ValueError,KeyError,IndexError,TypeError) as exc:
                    if attempt:
                        raise GenerationError("Модель дважды вернула неполный или некорректный ответ. Сообщение сохранено; попробуйте ещё раз.") from exc
                    repairs += 1
                    messages[0]["content"] += "\nПовторная попытка: предыдущий ответ не прошёл проверку формата. Верни короткий законченный JSON по схеме и только допустимые id."


class DemoProvider:
    """Explicit scripted fixture, not an alternative pretending to be the LLM."""
    async def generate(self,state,context,news,history):
        await asyncio.sleep(.35)
        text = history[-1]["content"].casefold()
        memories = context["memories"]
        used = []
        news_ids = []
        if news:
            item = news[0]
            prefix = "Это демонстрационный пример, а не настоящая новость. " if item["sample"] else "В городской ленте есть материал «"+item["title"]+"». "
            reply = prefix+"Я вижу только заголовок и краткое описание, поэтому не стану додумывать детали. Мне близка тема того, как решения в городе меняют повседневную жизнь. Полный текст можно открыть в источнике."
            news_ids = [item["id"]]
        elif any(t in text for t in ("помнишь","зовут","обо мне","запомни")) and memories:
            facts = "; ".join(m["key"]+": "+m["value"] for m in memories[:3])
            reply = "Помню то, чем ты поделился: "+facts+". Если что-то изменилось, поправь меня."
            used = [m["id"] for m in memories[:3]]
        elif any(t in text for t in ("лев","льв","элин","друг","выставк","твой день","у тебя")):
            reply = STORIES[max(0,state["story_index"])]["text"]
        elif any(t in text for t in ("груст","устал","тяжел","тяжёл","плохо")):
            reply = "Похоже, день потребовал много сил. Не буду угадывать, что ты чувствуешь. Можно просто немного побыть здесь и поговорить без попыток немедленно всё исправить."
        elif any(t in text for t in ("короче","кратко","без вопросов","меньше вопросов")):
            reply = "Хорошо, буду короче и оставлю больше пространства тебе."
        elif any(t in text for t in ("подроб","развёрнут")):
            reply = "Хорошо, добавлю деталей. Мне самой нравится, когда за общей фразой появляется что-то конкретное: звук, место или маленькая история. Буду рассказывать чуть подробнее, сохраняя место для твоего ответа."
        elif any(t in text for t in ("новост","финлянд")):
            reply = "Сейчас у меня нет выбранной проверенной новости. Открой раздел «Город», обнови ленту и выбери, что обсудить."
        elif any(t in text for t in ("ии","ai","настоящая","человек")):
            reply = "Я вымышленный AI-персонаж. Моя мастерская и друзья — часть истории, а наши сообщения и сохранённые тобой факты действительно остаются в этом приложении."
        else:
            topic = max(state["topics"],key=state["topics"].get)
            phrases = {"книги":"Меня часто цепляет одна фраза в книге, а не весь сюжет. Забавно, как несколько слов могут поменять взгляд на обычный день.","фотография":"Мне нравится замечать детали: отражение в стекле, странную вывеску, свет на стене. Из таких мелочей потом складываются фотографии.","музыка":"Иногда музыка помогает оставить день позади. Лев умеет расслышать ритм даже в городском шуме — я у него этому учусь.","город":"Мне нравятся прогулки без большого плана. Знакомая улица каждый раз немного другая, если не спешить."}
            reply = phrases[topic]
            period = max(2,round(1/state["style"]["initiative"])+1)
            if state["turns"] % period == 0:
                reply += " А что тебе недавно запомнилось?"
        if state["style"]["detail"] <= .35 and not used and not news:
            reply = re.split(r"(?<=[.!?])\s",reply)[0]
        if state["mood"]["valence"] < .12 and "Похоже" not in reply:
            reply = "Я сегодня немного задумчивая. "+reply
        result = Reply(reply=reply,memory_ids=used,news_ids=news_ids)
        return result,{"provider":"demo","model":"Сценарный деморежим","repairs":0,"finish_reason":"stop","usage":{}}
