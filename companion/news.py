"""Bounded RSS ingestion, with durable cache and an honestly labelled fixture."""
import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
from html.parser import HTMLParser
import json
from urllib.parse import urlparse
from xml.etree.ElementTree import ParseError

from defusedxml.ElementTree import fromstring
import httpx

from .config import ROOT
from .store import now


class PlainText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self,data):
        self.parts.append(data)


def clean(value,limit):
    parser = PlainText()
    parser.feed(value or "")
    return " ".join(" ".join(parser.parts).split())[:limit]


def parse_feed(content):
    if len(content) > 1_000_000:
        raise ValueError("Лента слишком большая")
    root = fromstring(content)
    items = []
    for row in root.findall(".//item")[:25]:
        url = (row.findtext("link") or "").strip()
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in {"yle.fi","www.yle.fi","www.hel.fi","hel.fi"}:
            continue
        title = clean(row.findtext("title"),240)
        if not title:
            continue
        raw_date = row.findtext("pubDate") or ""
        try:
            published = parsedate_to_datetime(raw_date).astimezone(timezone.utc).isoformat()
        except (ValueError,TypeError,OverflowError):
            published = ""
        source = "Город Хельсинки · официальный сайт" if parsed.hostname in {"www.hel.fi","hel.fi"} else "Yle News · Финляндия"
        items.append({"id":hashlib.sha256(url.encode()).hexdigest()[:16],"title":title,"summary":clean(row.findtext("description"),550),"url":url,"source":source,"published":published,"sample":False})
    if not items:
        raise ValueError("В ленте нет подходящих публикаций")
    return items[:8]


class NewsService:
    def __init__(self,settings):
        self.settings = settings
        self.path = settings.data_dir / "news-cache.json"
        self.lock = asyncio.Lock()
        self.last_attempt = 0.0
        try:
            self.cache = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self.cache.get("items"),list):
                raise ValueError("Invalid cache")
        except (OSError,ValueError,AttributeError):
            self.cache = {"items":json.loads((ROOT / "knowledge/news_sample.json").read_text(encoding="utf-8")),"fetched_at":None,"status":"sample"}

    def snapshot(self):
        result = dict(self.cache)
        stamp = result.get("fetched_at")
        if stamp and (datetime.now(timezone.utc)-datetime.fromisoformat(stamp)).total_seconds() > 3600:
            result["status"] = "cached"
        return result

    async def refresh(self):
        async with self.lock:
            loop = asyncio.get_running_loop()
            if loop.time()-self.last_attempt < 30:
                return self.snapshot()
            self.last_attempt = loop.time()
            try:
                # The URL is operator config, never supplied by a chat or the model.
                async with httpx.AsyncClient(timeout=12,follow_redirects=False,trust_env=False) as client:
                    async with client.stream("GET",self.settings.news_url,headers={"User-Agent":"LivingCompanion/0.1"}) as response:
                        response.raise_for_status()
                        content = bytearray()
                        async for part in response.aiter_bytes():
                            content.extend(part)
                            if len(content) > 1_000_000:
                                raise ValueError("RSS exceeds limit")
                items = parse_feed(bytes(content))
                result = {"items":items,"fetched_at":now(),"status":"live"}
                temp = self.path.with_suffix(".tmp")
                temp.write_text(json.dumps(result,ensure_ascii=False),encoding="utf-8")
                temp.replace(self.path)
                self.cache = result
            except (httpx.HTTPError,OSError,ValueError,ParseError):
                self.cache = {**self.cache,"status":"cached" if self.cache.get("fetched_at") else "sample","error":"Не удалось обновить новости. Показаны сохранённые данные."}
            return self.snapshot()
