import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.getenv("CALLBOT_DATA_DIR", ROOT / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)


def env(name: str, default: str | None = None, required: bool = False) -> str:
    val = os.getenv(name, default)
    if required and not val:
        raise RuntimeError(f"Missing {name} in .env")
    return val or ""


def my_name() -> str:
    return env("MY_NAME", "the account holder")


def my_phone() -> str:
    return env("MY_PHONE")


def claude_model() -> str:
    return env("CLAUDE_MODEL", "claude-sonnet-5-5")
