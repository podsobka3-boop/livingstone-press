"""Загрузка настроек, серии и секретов."""
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = ROOT / "data"
IMAGES = ROOT / "images"
COVERS = ROOT / "covers"
FONTS = ROOT / "fonts"


def _load(path: Path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


SETTINGS = _load(CONFIG / "settings.yaml")
STOPLIST = _load(CONFIG / "stoplist.yaml")
TZ = ZoneInfo(SETTINGS["timezone"])


def series(series_id: str | None = None) -> dict:
    sid = series_id or SETTINGS["series"]
    return _load(CONFIG / "series" / f"{sid}.yaml")


def editorial_guide() -> str:
    return (CONFIG / "style" / "editorial.md").read_text(encoding="utf-8")


def now() -> datetime:
    return datetime.now(TZ)


def parse_when(value: str) -> datetime:
    """'2026-12-22 17:00' в московском времени."""
    return datetime.strptime(value.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=TZ)


def fmt_when(dt: datetime) -> str:
    return dt.astimezone(TZ).strftime("%Y-%m-%d %H:%M")


def secret(name: str, required: bool = True) -> str | None:
    value = os.environ.get(name, "").strip()
    if required and not value:
        raise RuntimeError(
            f"Нет секрета {name}. Добавьте его в GitHub: Settings → Secrets and variables → Actions."
        )
    return value or None


def illustration_style() -> str:
    text = (CONFIG / "style" / "illustration.md").read_text(encoding="utf-8")
    return text.split("STYLE:", 1)[1].strip()


def normalize_status(issue: dict) -> tuple[str, str]:
    """Статус и замечание: «на доработку: убрать вторую фразу» → ('на доработку', 'убрать вторую фразу')."""
    raw = (issue.get("статус") or "").strip()
    low = raw.lower()
    for st in ("на доработку", "одобрен", "отклонён", "отклонен"):
        if low.startswith(st):
            note = raw[len(st):].strip(" :.,—-\n")
            return ("отклонён" if st == "отклонен" else st), note
    return low, ""


def find_image(issue_id: str) -> str | None:
    """Картинка, названная по номеру выпуска: R03.jpg, R03_любое.png …"""
    if not IMAGES.exists():
        return None
    for p in sorted(IMAGES.iterdir()):
        stem = p.stem.lower()
        if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") and (stem == issue_id.lower() or stem.startswith(issue_id.lower() + "_")):
            return p.name
    return None
