"""Экстрактор фактов: языковая модель достаёт из фрагментов карточки фактов,
скрипт проверяет, что выдержка-основание действительно есть во фрагменте.

Модель — не источник: она видит только переданные фрагменты. Статус «проверен»
ставит только человек.
"""
import re

from . import journal, llm, sheets
from .config import SETTINGS, fmt_when, now, series
from .corpus import load_fragments

SERVICE = "Экстрактор фактов"

SYSTEM = """Ты помогаешь редакции исторического Telegram-канала Livingstone press.
Тебе дают фрагменты источников с id. Твоя задача — выписать факты для эпизода серии.

Правила:
— Используй только текст фрагментов. Чего нет во фрагментах, того не пиши. Ничего не добавляй по памяти.
— excerpt — ДОСЛОВНАЯ выдержка из фрагмента на языке оригинала (20–300 знаков), на которой держится факт. Не переводи и не правь её.
— claim — утверждение по-русски, одно предложение, нейтрально, без оценок людей.
— Даты пиши как в источнике. Если в источнике нет даты, оставь пустую строку.
— Если источники расходятся, запиши обе версии отдельными карточками и поставь conflict: true.
— Числа не округляй.
— Не оценивай людей и события. Не делай выводов, которых нет в тексте.
— Выпиши от 6 до 15 фактов, самые важные для эпизода: кто, где, когда, сколько, что решили и почему.

Ответ — только JSON-массив внутри тегов <json></json>. Каждый элемент:
{"claim": "...", "date": "...", "place": "...", "people": "...", "fragment_id": "...", "excerpt": "...", "conflict": false}"""


def _norm(text: str) -> str:
    text = text.lower()
    text = re.sub(r"[\"'“”‘’«»_*]", "", text)
    text = re.sub(r"[\s\-–—]+", " ", text)
    return text.strip(" .,;:")


def select_fragments(fragments, keywords, limit):
    if not keywords:
        return []
    scored = []
    for frag in fragments:
        low = frag["text"].lower()
        digits = sum(ch.isdigit() for ch in low) / max(1, len(low))
        if digits > 0.04 or "facing p" in low:
            continue  # оглавления, списки иллюстраций, указатели
        score = sum(low.count(k.lower()) for k in keywords)
        distinct = sum(1 for k in keywords if k.lower() in low)
        if distinct >= 2:
            scored.append((distinct * 3 + score, frag))
    scored.sort(key=lambda x: -x[0])
    # не больше половины выборки из одного источника — чтобы были оба участника гонки
    picked, per_source = [], {}
    for _, frag in scored:
        sid = frag["source_id"]
        if per_source.get(sid, 0) >= max(3, limit // 2 + 1):
            continue
        picked.append(frag)
        per_source[sid] = per_source.get(sid, 0) + 1
        if len(picked) >= limit:
            break
    return picked


def extract(episode_id: str, series_id: str | None = None):
    s = series(series_id)
    ep = s["episodes"][episode_id]
    if ep.get("manual_facts"):
        journal.log(SERVICE, episode_id, "эпизод с ручными фактами", "пропуск",
                    "факты вносит редактор в лист «Факты»")
        return []
    fragments = load_fragments(s["id"])
    if not fragments:
        journal.log(SERVICE, episode_id, "нет корпуса", "стоп", "сначала запустите «1. Корпус»")
        raise SystemExit(1)
    picked = select_fragments(fragments, ep["keywords"], SETTINGS["limits"]["fragments_per_episode"])
    if not picked:
        journal.log(SERVICE, episode_id, "подбор фрагментов", "стоп", "ни один фрагмент не подошёл по ключевым словам")
        raise SystemExit(1)

    by_id = {f["id"]: f for f in picked}
    user = (
        f"Серия: {s['title']} ({s['tagline']}).\nЭпизод: {ep['title']} ({ep['period']}).\n\n"
        "Фрагменты:\n\n" + "\n\n".join(
            f"[{f['id']}] {f['source_title']} — {f['location']}\n{f['text']}" for f in picked
        )
    )
    cards, model, tokens = llm.ask_json(SYSTEM, user, "model_facts", SETTINGS["llm"]["temperature_facts"])
    if not isinstance(cards, list):
        raise ValueError("Экстрактор вернул не список")

    existing = [r for r in sheets.rows("facts") if r["эпизод"] == episode_id]
    known_claims = {_norm(r["утверждение"]) for r in existing}
    n = len(existing)
    out, accepted, rejected = [], 0, 0
    for card in cards:
        claim = str(card.get("claim", "")).strip()
        if not claim or _norm(claim) in known_claims:
            continue
        frag = by_id.get(str(card.get("fragment_id", "")).strip())
        excerpt = str(card.get("excerpt", "")).strip()
        reason = ""
        if not frag:
            reason = "ссылка на фрагмент, которого не было во входе"
        elif len(excerpt) < 15:
            reason = "нет выдержки-основания"
        elif _norm(excerpt) not in _norm(frag["text"]):
            reason = "выдержки нет во фрагменте (модель могла дописать по памяти)"
        n += 1
        status = "отбракован автоматически" if reason else "кандидат"
        accepted += 0 if reason else 1
        rejected += 1 if reason else 0
        out.append({
            "id": f"F-{episode_id}-{n:03d}",
            "эпизод": episode_id,
            "утверждение": claim,
            "дата": card.get("date", ""),
            "стиль_даты": (frag or {}).get("date_style", ""),
            "место": card.get("place", ""),
            "участники": card.get("people", ""),
            "фрагмент_id": card.get("fragment_id", ""),
            "источник": f"{(frag or {}).get('source_title', '')} — {(frag or {}).get('location', '')}",
            "уровень": (frag or {}).get("level", ""),
            "выдержка": excerpt,
            "расхождение": "да" if card.get("conflict") else "",
            "статус": status,
            "формулировка": "",
            "комментарий_редактора": reason,
            "создал": f"{model} + скрипт сверки",
            "создано": fmt_when(now()),
        })
    sheets.append("facts", out)
    journal.log(SERVICE, episode_id, "карточки фактов", "ок",
                f"{len(picked)} фрагментов → {accepted} кандидатов, {rejected} отбраковано автоматически; токены {tokens}")
    return out


def approved_facts(episode_ids) -> list[dict]:
    ids = set(episode_ids)
    return [r for r in sheets.rows("facts")
            if r["эпизод"] in ids and r["статус"].strip().lower() in ("проверен", "спорный")]
