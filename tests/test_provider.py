import httpx
import pytest

from companion.config import Settings
from companion.provider import GenerationError, LlamaProvider


async def test_context_count_drops_old_turns_and_retains_current(tmp_path):
    calls = []
    def handle(request):
        import json
        data = json.loads(request.content)
        if request.url.path == "/apply-template":
            calls.append(data["messages"])
            return httpx.Response(200,json={"prompt":str(len(data["messages"]))})
        return httpx.Response(200,json={"tokens":[1]*(7500 if data["content"] == "4" else 2000)})
    provider = LlamaProvider(Settings(data_dir=tmp_path))
    messages = [{"role":"system","content":"rules"},{"role":"user","content":"old"},{"role":"assistant","content":"old reply"},{"role":"user","content":"current"}]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        assert await provider.fit_context(client,messages) == 2000
    assert messages == [{"role":"system","content":"rules"},{"role":"user","content":"current"}]
