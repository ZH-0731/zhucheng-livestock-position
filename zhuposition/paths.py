from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
DOCS_DIR = ROOT / "docs"
ASSETS_DIR = DOCS_DIR / "assets"
TESTS_DIR = ROOT / "tests"


def load_json(path: Path | str, default: Any = None) -> Any:
    path = Path(path)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path | str, data: Any) -> None:
    """Write pretty UTF-8 JSON atomically enough for a single GitHub runner."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_config() -> dict[str, Any]:
    return {
        "rules": load_json(CONFIG_DIR / "rules.json"),
        "sources": load_json(CONFIG_DIR / "sources.json"),
    }


def data_path(name: str) -> Path:
    return DATA_DIR / name


def source_by_id(sources: dict[str, Any], source_id: str) -> dict[str, Any] | None:
    for source in sources.get("sources", []):
        if source.get("id") == source_id:
            return source
    return None

