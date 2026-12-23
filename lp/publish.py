"""Диспетчер по расписанию (каждые 10 минут):
готовит черновики к сроку, публикует одобренное, закрывает голосования,
напоминает редактору и разбирается с непонятными состояниями."""
from datetime import timedelta

from . import checks, cover, draft, journal, report, sheets, tg
from .config import SETTINGS, fmt_when, normalize_status, now, parse_when, series
from .facts import approved_facts

SERVICE = "Публикатор"


def _has_votes(issue_id, votes):
    return any(v["выпуск"] == issue_id for v in votes)


def run():
    s = series()
    issues = sheets.rows("issues")
    by_id = {i["id"]: i for i in issues}
    votes = sheets.rows("votes")
    t = now()
    sch = SETTINGS["schedule"]

    for issue in sorted(issues, key=lambda i: i["выход"]):
        status, _note = normalize_status(issue)
        if status not in ("опубликован", "публикуется"):
            issue = draft.attach_image(issue)
        try:
            when = parse_when(issue["выход"])
        except ValueError:
            journal.log(SERVICE, issue["id"], "разбор даты выхода", "ошибка", issue["выход"])
            continue

        # 1. Закрыть голосование и запустить зависимые выпуски (триггер-событие)
        if status == "опубликован" and issue.get("poll_message_id") and issue.get("закрыть_опрос"):
            if parse_when(issue["закрыть_опрос"]) <= t and not _has_votes(issue["id"], votes):
                close_poll(issue)
                votes = sheets.rows("votes")
            continue

        # 2. Черновик к сроку
        if status in ("план", "на доработку", ""):
            ahead = sch["draft_ahead_hours"]
            if issue["рубрика"] == "мастерская":
                ahead = sch["workshop_ahead_hours"]  # в тексте живые цифры — пишем ближе к выходу
            if status != "на доработку" and when - t > timedelta(hours=ahead):
                continue
            dep = issue.get("зависит_от") or issue.get("решает")
            if dep and not _has_votes(dep, votes):
                continue  # ждём итогов голосования
            if status == "на доработку":
                journal.log(SERVICE, issue["id"], "возвращён на доработку редактором", "переписываю",
                            issue.get("комментарий_редактора", ""))
            try:
                draft.generate(issue, by_id)
            except Exception as exc:
                journal.log(SERVICE, issue["id"], "черновик", "сбой", str(exc))
                note = "черновик не собрался, пробую снова"
                if issue.get("проверки") != note:  # одно сообщение, а не каждые 10 минут
                    sheets.update("issues", issue["_row"], {"проверки": note})
                    tg.notify_editor(f"{issue['id']}: черновик не собрался — {exc}. Повторю при следующей проверке.")
            continue

        # 3. Публикация одобренного
        if status == "одобрен" and when <= t:
            publish(issue, s, by_id)
            continue

        # 4. Напоминание: скоро выход, а одобрения нет
        if status in ("на проверке", "отбракован", "нужно решение") and not issue.get("напоминание"):
            if when - t <= timedelta(hours=sch["remind_before_hours"]):
                tg.notify_editor(f"Через {max(0, int((when - t).total_seconds() // 60))} мин выход {issue['id']} "
                                 f"(«{issue.get('заголовок', '')}»), а статус «{issue['статус']}». "
                                 "Без одобрения бот не публикует — выпуск подождёт.")
                sheets.update("issues", issue["_row"], {"напоминание": fmt_when(t)})
                journal.log(SERVICE, issue["id"], "напоминание редактору", "отправлено")
            continue

        # 5. Зависшая публикация: не знаем, вышла ли
        if status == "публикуется":
            started = issue.get("опубликовано")
            if started and t - parse_when(started) > timedelta(minutes=sch["stuck_publishing_minutes"]):
                sheets.update("issues", issue["_row"], {"статус": "неизвестно"})
                tg.notify_editor(
                    f"{issue['id']}: публикация началась в {started}, но подтверждения нет. Повторно НЕ публикую. "
                    "Проверьте канал: если пост есть — впишите message_id и статус «опубликован»; "
                    "если нет — верните статус «одобрен».")
                journal.log(SERVICE, issue["id"], "зависшая публикация", "остановлено, нужен редактор")

    report.refresh_if_old()


def publish(issue, s, by_id=None):
    issue = draft.attach_image(issue)
    if issue.get("message_id"):
        journal.log(SERVICE, issue["id"], "публикация", "пропуск", "message_id уже есть — второй раз не публикуем")
        return
    episodes = [issue["эпизод"]] + ([issue["след_эпизод"]] if issue.get("след_эпизод") else [])
    facts = approved_facts(episodes)
    extra = issue["бриф"] + " " + s.get("tagline", "") + " " + " ".join(
        s["episodes"].get(ep, {}).get("period", "") for ep in episodes) + " " + " ".join(
        f"{v['вариант']} {v['доля']} {v['всего']}" for v in sheets.rows("votes")
        if v["выпуск"] in (issue.get("зависит_от"), issue.get("решает"))
    ) + " " + (by_id or {}).get(issue.get("решает"), {}).get("пояснение", "")
    # цифры «Из мастерской» сверяем со сводкой, по которой писался текст: текущая уже успела измениться
    extra += " " + issue.get("снимок_сводки", "")
    problems = checks.check(issue, facts, extra, now().year)
    if problems:
        sheets.update("issues", issue["_row"], {"статус": "отбракован", "проверки": "; ".join(problems)})
        journal.log(SERVICE, issue["id"], "финальная проверка перед выпуском", "не прошла", "; ".join(problems))
        tg.notify_editor(f"{issue['id']} не опубликован: после правок текст не прошёл проверки — "
                         + "; ".join(problems))
        return

    t = now()
    sheets.update("issues", issue["_row"], {"статус": "публикуется", "опубликовано": fmt_when(t)})
    text = checks.full_post(issue)
    try:
        path = cover.build(issue, s["title"], parse_when(issue["выход"]))
    except FileNotFoundError as exc:
        path = None
        journal.log(SERVICE, issue["id"], "обложка", "нет файла, выпуск без картинки", str(exc))
    try:
        if path:
            with open(path, "rb") as f:
                msg = tg.call("sendPhoto", files={"photo": f}, chat_id=tg.channel(),
                              caption=text, parse_mode="HTML")
        else:
            msg = tg.call("sendMessage", chat_id=tg.channel(), text=text, parse_mode="HTML",
                          disable_web_page_preview=True)
    except Exception as exc:
        # сеть упала — неизвестно, ушло ли сообщение; статус «публикуется» разберёт следующий запуск
        journal.log(SERVICE, issue["id"], "отправка поста", "сбой", str(exc))
        tg.notify_editor(f"{issue['id']}: ошибка при отправке ({exc}). Повтор только после проверки канала.")
        return

    changes = {"message_id": msg["message_id"], "ссылка": tg.channel_link(msg["message_id"]),
               "статус": "опубликован", "опубликовано": fmt_when(t)}
    if issue.get("вопрос"):
        opts = checks.options_list(issue)
        try:
            poll = tg.call("sendPoll", chat_id=tg.channel(), question=issue["вопрос"],
                           options=[{"text": o} for o in opts], type="quiz", is_anonymous=True,
                           correct_option_id=int(issue["верный"]) - 1,
                           explanation=issue["пояснение"])
            hours = float(issue.get("опрос_часов") or 24)
            changes.update({"poll_message_id": poll["message_id"],
                            "закрыть_опрос": fmt_when(t + timedelta(hours=hours))})
        except Exception as exc:
            changes["проверки"] = f"пост вышел, викторина не отправилась: {exc}"
            tg.notify_editor(f"{issue['id']}: пост вышел, а викторина — нет ({exc}). Пост не повторяю.")
    sheets.update("issues", issue["_row"], changes)
    journal.log(SERVICE, issue["id"], "публикация", "опубликован", changes["ссылка"])


def close_poll(issue):
    try:
        poll = tg.call("stopPoll", chat_id=tg.channel(), message_id=int(issue["poll_message_id"]))
    except Exception as exc:
        journal.log("Сборщик голосов", issue["id"], "закрытие викторины", "сбой", str(exc))
        return
    total = poll.get("total_voter_count", 0)
    correct = poll.get("correct_option_id")
    t = fmt_when(now())
    rows = []
    for i, opt in enumerate(poll.get("options", [])):
        count = opt.get("voter_count", 0)
        rows.append({"выпуск": issue["id"], "вопрос": issue["вопрос"], "вариант": opt["text"],
                     "голосов": count, "доля": f"{round(100 * count / total) if total else 0}%",
                     "верный": "да" if i == correct else "", "всего": total, "закрыто": t})
    sheets.append("votes", rows)
    summary = "; ".join(f"{r['вариант']} — {r['доля']}" for r in rows)
    journal.log("Сборщик голосов", issue["id"], "итоги викторины", "записаны", f"всего {total}: {summary}")
    tg.notify_editor(f"Итоги {issue['id']} (всего {total}):\n{summary}\nЗависимые выпуски соберутся автоматически.")
