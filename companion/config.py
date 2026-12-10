from dataclasses import dataclass, field
from pathlib import Path
import os

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv()


@dataclass
class Settings:
    mode: str = field(default_factory=lambda: os.getenv("COMPANION_MODE", "demo"))
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("COMPANION_DATA_DIR", "data")))
    model_url: str = field(default_factory=lambda: os.getenv("COMPANION_MODEL_URL", "http://127.0.0.1:8091").rstrip("/"))
    model_alias: str = field(default_factory=lambda: os.getenv("COMPANION_MODEL_ALIAS", "SILLY-Gemma-4-E2B"))
    model_path: str = field(default_factory=lambda: os.getenv("COMPANION_MODEL_PATH", ""))
    llama_server: str = field(default_factory=lambda: os.getenv("COMPANION_LLAMA_SERVER", ""))
    gpu_layers: int = field(default_factory=lambda: int(os.getenv("COMPANION_GPU_LAYERS", "0")))
    model_timeout: float = field(default_factory=lambda: float(os.getenv("COMPANION_MODEL_TIMEOUT", "180")))
    news_url: str = field(default_factory=lambda: os.getenv("COMPANION_NEWS_URL", "https://feeds.yle.fi/uutiset/v1/recent.rss?publisherIds=YLE_NEWS"))

    def __post_init__(self):
        if self.mode not in {"demo", "llama"}:
            raise ValueError("COMPANION_MODE must be demo or llama")
        self.data_dir = Path(self.data_dir)
