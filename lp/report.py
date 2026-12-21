"""Сводка: производство (сделано / отбраковано) и аудитория. Пишется в лист «Сводка»."""
from . import journal, sheets, tg
from .config import fmt_when, now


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
    polls = {}
    for v in votes:
        polls.setdefault(v["выпуск"], int(v["всего"] or 0))
    views = {i["id"]: int(i["просмотры"]) for i in published if (i.get("просмотры") or "").isdigit()}
    share = [polls[k] / views[k] for k in polls if views.get(k)]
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
        ("Викторин закрыто", len(polls), ""),
        ("Голосов всего", sum(polls.values()), ""),
        ("Средняя доля проголосовавших от просмотров",
         f"{round(100 * sum(share) / len(share))}%" if share else "нет данных о просмотрах", "цель 20%"),
        ("Подписчиков в канале", subscribers, "Bot API getChatMemberCount"),
    ]
    sheet = sheets.ws("summary")
    sheet.batch_clear(["A2:D100"])
    sheets.append("summary", [{"метрика": m, "значение": v, "пояснение": p, "обновлено": t} for m, v, p in metrics])
    journal.log("Аналитика", "сводка", "обновлена", "ок", f"подписчиков: {subscribers}")
