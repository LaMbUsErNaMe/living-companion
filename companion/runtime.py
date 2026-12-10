"""Starts only the configured local model and stops only the child it owns."""
import asyncio
from pathlib import Path
import socket
import subprocess
from urllib.parse import urlparse

import httpx
import psutil


class ModelRuntime:
    def __init__(self,settings):
        self.settings = settings
        self.process = None
        self.log = None
        self.lock = asyncio.Lock()

    async def status(self):
        if self.settings.mode == "demo":
            return {"ready":True,"mode":"demo","label":"Деморежим · сценарные ответы","owned":False,"configured":False}
        ready = False
        try:
            async with httpx.AsyncClient(timeout=1.5,trust_env=False) as client:
                response = await client.get(self.settings.model_url+"/v1/models")
                response.raise_for_status()
                ready = any(m["id"] == self.settings.model_alias for m in response.json().get("data",[]))
        except (httpx.HTTPError,ValueError,KeyError):
            pass
        alive = self.process is not None and self.process.poll() is None
        return {"ready":ready,"mode":"llama","label":self.settings.model_alias,"owned":alive,"loading":alive and not ready,"configured":bool(self.settings.llama_server and self.settings.model_path)}

    async def start(self):
        async with self.lock:
            status = await self.status()
            if status["ready"] or status.get("loading"):
                return status
            binary,model = Path(self.settings.llama_server),Path(self.settings.model_path)
            if not binary.is_file() or not model.is_file():
                raise ValueError("Укажите существующие COMPANION_LLAMA_SERVER и COMPANION_MODEL_PATH в .env.")
            parsed = urlparse(self.settings.model_url)
            if parsed.hostname not in {"127.0.0.1","localhost"} or parsed.scheme != "http":
                raise ValueError("Автозапуск доступен только на локальном HTTP-адресе.")
            if psutil.virtual_memory().available < 5*1024**3:
                raise ValueError("Для загрузки этого профиля нужно хотя бы 5 ГБ свободной оперативной памяти.")
            if psutil.WINDOWS:
                import ctypes
                class MemoryStatus(ctypes.Structure):
                    _fields_ = [("length",ctypes.c_ulong),("load",ctypes.c_ulong)]+[(name,ctypes.c_ulonglong) for name in ("total_phys","avail_phys","total_page","avail_page","total_virtual","avail_virtual","extended")]
                memory = MemoryStatus()
                memory.length = ctypes.sizeof(memory)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)) and memory.avail_page < 5*1024**3:
                    raise ValueError("Недостаточно свободного лимита памяти Windows (commit): нужно 5 ГБ.")
            port = parsed.port or 80
            with socket.socket() as probe:
                probe.bind(("127.0.0.1",port))
            if self.log:
                self.log.close()
            self.log = (self.settings.data_dir / "model.log").open("ab")
            args = [str(binary),"--model",str(model),"--alias",self.settings.model_alias,
                    "--host","127.0.0.1","--port",str(port),"--ctx-size","8192","--parallel","1",
                    "--n-gpu-layers",str(self.settings.gpu_layers),"--jinja","--no-context-shift",
                    "--no-webui","--no-mmproj","--no-agent","--offline","--fit","off",
                    "--cache-ram","256","--no-cache-idle-slots","--reasoning","off","--threads","6",
                    "--cors-origins",self.settings.model_url]
            self.process = subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=self.log,stderr=self.log,
                                            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            return await self.status()

    async def stop(self):
        async with self.lock:
            if self.process is not None and self.process.poll() is None:
                self.process.terminate()
                try:
                    await asyncio.to_thread(self.process.wait,10)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    await asyncio.to_thread(self.process.wait,5)
            self.process = None
            if self.log:
                self.log.close()
                self.log = None
            return await self.status()
