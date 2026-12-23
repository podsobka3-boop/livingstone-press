"""Сводка: производство (сделано / отбраковано) и аудитория. Пишется в лист «Сводка»."""
import re

import requests

from . import journal, sheets, tg
from .config import fmt_when, now, parse_when


def _num(text: str) -> int:
    text = text.strip().replace(" ", "").replace(",", ".")
    mult = {"K": 1000, "M": 1000000}.get(text[-1:].upper(), 1)
    return int(float(re.sub(r"[^\d.]", "", text) or 0) * mult)


def channel_stats() -> dict:
    """Просмотры, реакции и голоса из публичной веб-версии канала (Bot API их не отдаёт)."""
    name = tg.channel().lstrip("@")
    resp = requests.get(f"https://t.me/s/{name}", timeout=30,
                        headers={"User-Agent": "Mozilla/5.0 (LivingstonePress editorial stats)"})
    resp.raise_for_status()
    out = {}
    parts = re.split(r'data-post="' + re.escape(name) + r'/(\d+)"', resp.text, flags=re.I)
    for mid, html in zip(parts[1::2], parts[2::2]):
        views = re.search(r'tgme_widget_message_views"[^>]*>([^<]+)<', html)
        voters = re.search(r'tgme_widget_message_(?:poll_)?voters"[^>]*>\s*([\d.,KM]+)', html)
        reactions = re.findall(r'class="tgme_reaction[^"]*"[^>]*>.*?</i>\s*([\d.,KM]+)', html, re.S)
        out[mid] = {"views": _num(views.group(1)) if views else None,
                    "voters": _num(voters.group(1)) if voters else None,
                    "reactions": sum(_num(r) for r in reactions)}
    return out


def refresh_if_old(minutes: int = 60):
    rows = sheets.rows("summary")
    try:
        fresh = rows and (now() - parse_when(rows[0]["обновлено"])).total_seconds() < minutes * 60
    except ValueError:
        fresh = False
    if not fresh:
        run()


def run():
    issues = sheets.rows("issues")
    facts = sheets.rows("facts")
    votes = sheets.rows("votes")
    log = sheets.rows("journal")
    t = fmt_when(now())

    def count(rows, field, value):
        return sum(1 for r in rows if r.get(field, "").strip().lower() == value)

    published = [i for i in issues if i["статус"].strip().lower() == "опубликован"]
    auto_rejected_drafts = sum(1 for r in log if r["сервис"].startswith("Черновик")
                               and r["результат"] == "отбракован автоматически")
    closed = {}
    for v in votes:
        closed.setdefault(v["выпуск"], int(v["всего"] or 0))
    try:
        stats = channel_stats()
    except Exception as exc:
        stats = {}
        journal.log("Аналитика", "просмотры", "чтение веб-версии канала", "сбой", str(exc))
    opened, share, views_total = {}, [], 0
    for i in published:
        post = stats.get(i.get("message_id", ""), {})
        poll = stats.get(i.get("poll_message_id", ""), {})
        if post.get("views") is not None:
            views_total += post["views"]
            sheets.update("issues", i["_row"], {"просмотры": post["views"],
                                                "реакции": post["reactions"] + (poll.get("reactions") or 0)})
        if i.get("poll_message_id"):
            if i["id"] not in closed and poll.get("voters") is not None:
                opened[i["id"]] = poll["voters"]
            voted = closed.get(i["id"], opened.get(i["id"]))
            if voted is not None and poll.get("views"):
                share.append(voted / poll["views"])
    with_quiz = sum(1 for i in published if i.get("poll_message_id"))
    try:
        subscribers = tg.call("getChatMemberCount", chat_id=tg.channel())
    except Exception as exc:
        subscribers = f"не получено ({exc})"

    metrics = [
        ("Выпусков опубликовано", len(published), "статус «опубликован»"),
        ("Выпусков в работе", sum(1 for i in issues if i["статус"].strip().lower()
                                  in ("план", "на проверке", "одобрен", "на доработку")), ""),
        ("Черновиков отбраковано автоматически", auto_rejected_drafts, "попытки ИИ, не прошедшие проверки скрипта"),
        ("Выпусков отклонено редактором", count(issues, "статус", "отклонён"), ""),
        ("Отправлено на доработку редактором", sum(1 for r in log if "доработк" in r["событие"]), ""),
        ("Фактов-кандидатов всего", len(facts), ""),
        ("Фактов проверено редактором", count(facts, "статус", "проверен"), ""),
        ("Фактов спорных", count(facts, "статус", "спорный"), "подаются «по словам…»"),
        ("Фактов отклонено редактором", count(facts, "статус", "отклонён"), ""),
        ("Фактов отбраковано автоматически", count(facts, "статус", "отбракован автоматически"),
         "выдержки нет во фрагменте источника"),
        ("Викторин вышло", with_quiz, ""),
        ("Викторин, где голосование уже завершено", len(closed), "в остальных читатели ещё голосуют"),
        ("Голосов читателей всего", sum(closed.values()) + sum(opened.values()), "завершённые и идущие викторины"),
        ("Просмотров выпусков", views_total if stats else "нет данных", "без отдельных просмотров викторин"),
        ("Средняя доля проголосовавших от просмотров",
         f"{round(100 * sum(share) / len(share))}%" if share else "нет данных о просмотрах", "цель 20%"),
        ("Подписчиков в канале", subscribers, "Bot API getChatMemberCount"),
    ]
    sheet = sheets.ws("summary")
    sheets._retry(sheet.batch_clear, ["A2:D100"])
    sheets.append("summary", [{"метрика": m, "значение": v, "пояснение": p, "обновлено": t} for m, v, p in metrics])
    journal.log("Аналитика", "сводка", "обновлена", "ок", f"подписчиков: {subscribers}")
