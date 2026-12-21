"""Сборщик корпуса: скачивает тексты источников и режет их на фрагменты с метаданными.

Правила (ДЗ 3): берём только источники из списка серии; к фрагменту — ссылка, дата издания
и лицензия; OCR не «исправляем»; паузы между запросами; при сбое источник пропускается
и пишется в журнал, ничего не ищется «вместо».
"""
import json
import re
import time

import requests

from . import journal, sheets
from .config import DATA, fmt_when, now, series

UA = {"User-Agent": "LivingstonePress/1.0 (student media project; contact via GitHub)"}
FRAGMENT_CHARS = 1200
SERVICE = "Сборщик корпуса"


def fragments_path(series_id: str):
    return DATA / f"fragments_{series_id}.jsonl"


def load_fragments(series_id: str) -> list[dict]:
    path = fragments_path(series_id)
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def collect(series_id: str | None = None):
    s = series(series_id)
    sid = s["id"]
    existing = {f["source_id"] for f in load_fragments(sid)}
    all_fragments = [f for f in load_fragments(sid)]
    report = []
    for src in s["sources"]:
        if src["id"] in existing:
            journal.log(SERVICE, src["id"], "уже в корпусе", "пропуск", "повторно не качаем")
            report.append((src, sum(1 for f in all_fragments if f["source_id"] == src["id"])))
            continue
        try:
            if src["kind"] == "gutenberg":
                frags = _gutenberg(src)
            elif src["kind"] == "loc_gov":
                frags = _loc_gov(src)
            else:
                raise ValueError(f"неизвестный тип источника {src['kind']}")
        except Exception as exc:
            journal.log(SERVICE, src["id"], "скачивание", "сбой", str(exc))
            report.append((src, 0))
            continue
        all_fragments.extend(frags)
        journal.log(SERVICE, src["id"], "скачано и нарезано", "ок", f"{len(frags)} фрагментов")
        report.append((src, len(frags)))
        time.sleep(2)

    DATA.mkdir(exist_ok=True)
    with open(fragments_path(sid), "w", encoding="utf-8") as f:
        for frag in all_fragments:
            f.write(json.dumps(frag, ensure_ascii=False) + "\n")
    _register_sources(report)
    return all_fragments


def _register_sources(report):
    known = {r["id"]: r for r in sheets.rows("sources")}
    new_rows = []
    for src, count in report:
        item = {
            "id": src["id"], "название": src["title"], "тип": src["kind"],
            "уровень": src.get("level", ""), "ссылка": src.get("page") or src.get("url", ""),
            "лицензия": src.get("license", ""), "год": src.get("year", ""),
            "фрагментов": count, "получено": fmt_when(now()),
        }
        if src["id"] in known:
            sheets.update("sources", known[src["id"]]["_row"], {"фрагментов": count, "получено": item["получено"]})
        else:
            new_rows.append(item)
    sheets.append("sources", new_rows)


# --- Project Gutenberg -------------------------------------------------------

CHAPTER_RE = re.compile(r"^(CHAPTER\s+[IVXLC\d]+.*|[IVXLC]+\.\s+[A-Z].{3,80})$")
DIARY_DATE_RE = re.compile(
    r"^_?(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)_?,?\s*_?([A-Z][a-z]+)_?\.?\s*(\d{1,2})"
)


def _gutenberg(src) -> list[dict]:
    resp = requests.get(src["url"], headers=UA, timeout=90)
    resp.raise_for_status()
    resp.encoding = "utf-8"
    text = resp.text
    start = re.search(r"\*\*\*\s*START OF (THE|THIS) PROJECT GUTENBERG.*?\*\*\*", text)
    end = re.search(r"\*\*\*\s*END OF (THE|THIS) PROJECT GUTENBERG", text)
    body = text[start.end() if start else 0: end.start() if end else len(text)]
    paragraphs = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", body)]
    frags, buf, chapter, diary_date = [], [], "", ""
    for p in paragraphs:
        if not p:
            continue
        if CHAPTER_RE.match(p) and len(p) < 90:
            chapter = p
        m = DIARY_DATE_RE.match(p)
        if m:
            diary_date = f"{m.group(1)}, {m.group(2)} {m.group(3)}"
        buf.append(p)
        if sum(len(x) for x in buf) >= FRAGMENT_CHARS:
            frags.append(_frag(src, len(frags), " ".join(buf), chapter, diary_date))
            buf = []
    if buf:
        frags.append(_frag(src, len(frags), " ".join(buf), chapter, diary_date))
    return frags


def _frag(src, n, text, chapter="", diary_date=""):
    location = " · ".join(x for x in (chapter, diary_date, f"фрагмент {n + 1}") if x)
    return {
        "id": f"{src['id']}:{n + 1:04d}",
        "source_id": src["id"],
        "source_title": src["title"],
        "level": src.get("level", ""),
        "url": src.get("page") or src.get("url", ""),
        "location": location,
        "lang": "en",
        "date_style": "new",
        "text": text,
    }


# --- Library of Congress, Chronicling America --------------------------------

def _loc_gov(src) -> list[dict]:
    params = {"q": src["query"], "dates": src["dates"], "fo": "json", "c": src.get("max_items", 10)}
    resp = requests.get("https://www.loc.gov/collections/chronicling-america/",
                        params=params, headers=UA, timeout=90)
    resp.raise_for_status()
    results = resp.json().get("results", [])
    frags = []
    for item in results:
        text = item.get("full_text") or " ".join(item.get("description") or [])
        text = re.sub(r"\s+", " ", text or "").strip()
        if len(text) < 200:
            continue
        paper = item.get("partof_title") or item.get("title", "")
        if isinstance(paper, list):
            paper = paper[0] if paper else ""
        date = item.get("date", "")
        for chunk_start in range(0, min(len(text), 6000), FRAGMENT_CHARS):
            chunk = text[chunk_start:chunk_start + FRAGMENT_CHARS]
            frag = _frag(src, len(frags), chunk, f"{paper} {date}".strip())
            frag["url"] = item.get("url") or item.get("id", "")
            frag["ocr"] = True
            frags.append(frag)
        time.sleep(1)
    if not frags:
        raise RuntimeError("API ответил, но текста полос в выдаче нет")
    return frags
