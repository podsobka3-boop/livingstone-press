"""Черновик выпуска: языковая модель пишет текст и викторину по проверенным фактам,
скрипт проверяет, при провале модель переписывает (до N попыток), затем превью уходит редактору."""
from . import checks, cover, journal, llm, report, sheets, tg
from .config import SETTINGS, editorial_guide, find_image, illustration_style, normalize_status, now, parse_when, secret, series
from .facts import approved_facts

SERVICE = "Черновик (ИИ + проверки)"

RUBRIC_TASK = {
    "запуск": "Номер первый: объясни читателю, как устроена газета, и пригласи на первую серию. Викторины нет.",
    "завязка": "Завязка эпизода: расскажи, что происходит, как репортаж с места, и доведи до момента решения. "
               "Викторина — «Вы — <герой>. Что делаете?», верный вариант — как было на самом деле.",
    "а_если_бы": "Вымысел «А если бы…»: как пошла бы история, если бы герой поступил так, как выбрало большинство. "
                 "Ветка начинается в точке развилки и ничего не меняет до неё. Техника, связь, расстояния — как в эпоху. "
                 "Первая строка текста — ровно «⚠ Это вымысел». Последний абзац начинается с «А теперь факт:» и одним-двумя "
                 "предложениями по факт-листу возвращает к реальности. Не выдумывай телеграмм и писем под видом настоящих. "
                 "Не приписывай реальным людям пороков. Викторины нет.",
    "случилось": "«А случилось вот что»: сначала как было на самом деле в прошлой развилке (по факт-листу эпизода), "
                 "одной фразой — что выбирали читатели; затем переход к следующему эпизоду и новая развилка. "
                 "Викторина — по следующему эпизоду.",
    "утка": "Перебивка «Правда или утка»: перескажи газетную историю эпохи так, как её прочли читатели тогда, "
            "не раскрывая ответ в тексте. Викторина «Что из этого правда?», разгадка — в пояснении.",
    "карта": "Подпись к карте: 3–4 коротких абзаца, что видно на карте и почему это важно для гонки. Викторины нет.",
    "мастерская": "«Из мастерской»: честно и коротко расскажи, как делается газета, и что выбирали читатели. "
                  "Используй только сведения о системе и цифры из сводки ниже. Викторины нет.",
}

SYSTEM_TMPL = """Ты — выпускающий редактор-черновик газеты Livingstone press. Пишешь по-русски.
Ниже редакционный гайд. Следуй ему строго.

{guide}

Жёсткие правила черновика:
— Все даты, числа, имена и события — только из факт-листа или брифа. Чего там нет — не пиши.
— Если факт помечен как спорный, подавай его «по словам …» / «по книге …».
— Текст 500–{max_chars} знаков без заголовка. Короткие абзацы, разделённые пустой строкой. Без markdown. Эмодзи — только из навигационного набора гайда, в начале абзаца, не больше 4.
— Заголовок 3–8 слов, как газетная шапка, без точки в конце.
— Викторина: вопрос до 300 знаков, ровно 4 варианта до 90 знаков, верный — один, пояснение до 190 знаков с фактом.

image_scene — сцена для гравюры на английском, 40–80 слов: кто, где, что делают, время года, свет, ключевые предметы эпохи; люди вдалеке или со спины; без текста. Для рубрики «карта» — пустая строка.
Замечания редактора важнее общих правил гайда (тон, оформление, длина абзацев, эмодзи) — выполняй их.
Не нарушай только правила о фактах (цифры и имена из факт-листа) и о пометке вымысла.
Поля ответа: title, text, image_scene, quiz (question, options — ровно 4, correct — номер верного от 1 до 4, explanation).
Если викторины нет, заполни quiz пустыми строками, options — пустым списком, correct — 0."""


def _facts_block(facts):
    if not facts:
        return "(факт-лист пуст)"
    lines = []
    for f in facts:
        text = f.get("формулировка") or f["утверждение"]
        extra = " [СПОРНЫЙ — подавать «по словам…»]" if f["статус"].strip().lower() == "спорный" else ""
        date = f" ({f['дата']})" if f.get("дата") else ""
        lines.append(f"- {f['id']}{date}: {text}{extra} — источник: {f['источник']}")
    return "\n".join(lines)


def _votes_for(issue_id):
    return [v for v in sheets.rows("votes") if v["выпуск"] == issue_id]


def _branch_choice(votes):
    """Вариант для «А если бы…»: самый популярный НЕверный. Ничья — решает редактор."""
    wrong = [v for v in votes if v["верный"] != "да"]
    if not wrong:
        return None, "нет данных голосования"
    wrong.sort(key=lambda v: -int(v["голосов"] or 0))
    if len(wrong) > 1 and wrong[0]["голосов"] == wrong[1]["голосов"]:
        return None, "ничья: " + " / ".join(v["вариант"] for v in wrong if v["голосов"] == wrong[0]["голосов"])
    return wrong[0], ""


def _votes_summary(votes):
    if not votes:
        return "голосование ещё не проводилось"
    total = votes[0]["всего"]
    parts = [f"«{v['вариант']}» — {v['доля']}{' (как было)' if v['верный'] == 'да' else ''}" for v in votes]
    return f"проголосовали {total}: " + "; ".join(parts)


def _stats_text():
    return "\n".join(f"- {r['метрика']}: {r['значение']}" for r in sheets.rows("summary")) or "(сводки пока нет)"


def build_prompt(issue, s, issues_by_id):
    rubric = issue["рубрика"]
    episodes = [issue["эпизод"]] + ([issue["след_эпизод"]] if issue.get("след_эпизод") else [])
    facts = approved_facts(episodes)
    parts = [f"Серия: «{s['title']}» ({s['tagline']}).",
             f"Рубрика: {rubric}. Задача: {RUBRIC_TASK[rubric]}",
             f"Бриф: {issue['бриф']}"]
    for ep in episodes:
        e = s["episodes"].get(ep, {})
        parts.append(f"Эпизод {ep}: {e.get('title', '')} ({e.get('period', '')}). Идея развилки: {e.get('fork_idea', '—')}")
    parts.append("Проверенный факт-лист:\n" + _facts_block(facts))
    extra_allowed = " ".join([issue["бриф"], s.get("tagline", "")] +
                             [s["episodes"].get(ep, {}).get("period", "") for ep in episodes])

    if issue.get("зависит_от"):  # «А если бы…»
        dep = issues_by_id.get(issue["зависит_от"], {})
        votes = _votes_for(issue["зависит_от"])
        manual = (issue.get("комментарий_редактора") or "")
        choice, why = _branch_choice(votes)
        if "ветка:" in manual.lower():
            branch = manual.lower().split("ветка:", 1)[1].strip()
        elif choice:
            branch = choice["вариант"]
        else:
            return None, facts, f"нельзя выбрать ветку автоматически ({why}) — редактор пишет «ветка: …» в комментарии"
        parts.append(f"Развилка была: {dep.get('вопрос', '')}\nИтог голосования: {_votes_summary(votes)}\n"
                     f"Пиши ветку по варианту: «{branch}».")
        extra_allowed += " " + _votes_summary(votes)
    if issue.get("решает"):  # «А случилось вот что»
        prev = issues_by_id.get(issue["решает"], {})
        votes = _votes_for(issue["решает"])
        opts = checks.options_list(prev)
        correct = ""
        try:
            correct = opts[int(prev.get("верный", 0)) - 1]
        except (ValueError, IndexError):
            pass
        parts.append(f"Прошлая развилка: {prev.get('вопрос', '')}\nКак было на самом деле: «{correct}»\n"
                     f"Голоса читателей: {_votes_summary(votes)}")
        extra_allowed += " " + _votes_summary(votes) + " " + prev.get("пояснение", "")
    if rubric == "мастерская":
        report.run()  # только свежие цифры
        stats = _stats_text()
        issue["снимок_сводки"] = stats
        parts.append("Сводка конвейера и аудитории:\n" + stats)
        extra_allowed += " " + stats
    status, note = normalize_status(issue)
    feedback = " ".join(x for x in (note, issue.get("комментарий_редактора", ""), issue.get("_feedback", "")) if x).strip()
    if (status == "на доработку" or issue.get("_feedback")) and feedback:
        prev = f"Заголовок: {issue.get('заголовок', '')}\nТекст: {issue.get('текст', '')}"
        parts.append("Прошлая версия:\n" + prev + "\n\nЗамечания редактора — обязательно учти их: " + feedback)
    return "\n\n".join(parts), facts, extra_allowed


def generate(issue: dict, issues_by_id: dict | None = None):
    s = series()
    if issues_by_id is None:
        issues_by_id = {r["id"]: r for r in sheets.rows("issues")}
    rubric = issue["рубрика"]
    prompt, facts, extra = build_prompt(issue, s, issues_by_id)
    if prompt is None:
        sheets.update("issues", issue["_row"], {"статус": "нужно решение", "проверки": extra})
        journal.log(SERVICE, issue["id"], "выбор ветки", "стоп", extra)
        tg.notify_editor(f"{issue['id']}: {extra}")
        return None
    needs_facts = rubric in ("завязка", "случилось", "карта", "утка", "а_если_бы")
    if needs_facts and len(facts) < SETTINGS["limits"]["min_facts_for_draft"]:
        msg = f"в факт-листе {len(facts)} проверенных фактов, нужно хотя бы {SETTINGS['limits']['min_facts_for_draft']}"
        if issue.get("проверки") != msg:
            sheets.update("issues", issue["_row"], {"проверки": msg})
            journal.log(SERVICE, issue["id"], "подготовка черновика", "ждёт факты", msg)
        return None

    status_now, note = normalize_status(issue)
    if note or issue.get("_feedback"):
        keep = " | ".join(x for x in (issue.get("комментарий_редактора", ""), note, issue.get("_feedback", "")) if x)
        sheets.update("issues", issue["_row"], {"комментарий_редактора": keep})
    system = SYSTEM_TMPL.format(guide=editorial_guide(), max_chars=SETTINGS["limits"]["post_max_chars"] - 50)
    attempts = int(issue.get("попыток") or 0)
    feedback = ""
    problems = []
    candidate = dict(issue)
    for _ in range(SETTINGS["limits"]["draft_attempts"]):
        attempts += 1
        user = prompt + (f"\n\nПрошлая версия не прошла проверки. Исправь: {feedback}" if feedback else "")
        result, model, tokens = llm.ask_json(system, user, "model_draft", SETTINGS["llm"]["temperature_draft"])
        quiz = result.get("quiz") or {}
        candidate.update({
            "заголовок": result.get("title", "").strip().rstrip("."),
            "текст": result.get("text", "").strip(),
            "вопрос": quiz.get("question", "") if quiz else "",
            "варианты": "\n".join(o.strip() for o in quiz.get("options", [])) if quiz else "",
            "верный": str(quiz.get("correct", "")) if quiz else "",
            "пояснение": quiz.get("explanation", "") if quiz else "",
            "промт_иллюстрации": (illustration_style() + "\n\nSCENE: " + result["image_scene"].strip())
                                  if (result.get("image_scene") or "").strip() else "",
        })
        problems = checks.check(candidate, facts, extra, now().year)
        if not problems:
            break
        feedback = "; ".join(problems)
        journal.log(SERVICE, issue["id"], f"черновик, попытка {attempts}", "отбракован автоматически",
                    f"{feedback} | {model}, токены {tokens}")

    status = "на проверке" if not problems else "отбракован"
    sheets.update("issues", issue["_row"], {
        **{k: candidate[k] for k in ("заголовок", "текст", "вопрос", "варианты", "верный", "пояснение",
                                     "промт_иллюстрации")},
        "статус": status,
        "проверки": "пройдены" if not problems else "; ".join(problems),
        "попыток": attempts,
        **({"снимок_сводки": issue["снимок_сводки"]} if issue.get("снимок_сводки") else {}),
    })
    journal.log(SERVICE, issue["id"], f"черновик, попытка {attempts}",
                "на проверку редактору" if not problems else "отбракован, нужен редактор",
                "" if not problems else "; ".join(problems))
    send_preview({**issue, **candidate, "статус": status, "проверки": "; ".join(problems)}, s)
    return candidate


def send_preview(issue, s=None):
    s = s or series()
    sheet_url = f"https://docs.google.com/spreadsheets/d/{secret('SHEET_ID')}"
    when = parse_when(issue["выход"])
    issue = attach_image(issue)
    head = (f"ПРЕВЬЮ {issue['id']} · {issue['рубрика']} · выход {issue['выход']}\n"
            f"Статус: {issue['статус']}. Проверки: {issue.get('проверки') or 'пройдены'}\n")
    body = checks.full_post(issue).replace("<b>", "").replace("</b>", "").replace("<i>", "").replace("</i>", "")
    quiz = ""
    if issue.get("вопрос"):
        opts = checks.options_list(issue)
        mark = int(issue.get("верный") or 0)
        quiz = "\n\nВикторина: " + issue["вопрос"] + "\n" + "\n".join(
            ("✔ " if i + 1 == mark else "• ") + o for i, o in enumerate(opts)
        ) + "\nПояснение: " + issue.get("пояснение", "")
    tail = (f"\n\nЧтобы выпустить: в таблице поставьте статус «одобрен». Править можно прямо в ячейках, "
            f"перед публикацией скрипт проверит текст ещё раз.\n{sheet_url}")
    path = None
    try:
        path = cover.build(issue, s["title"], when)
    except FileNotFoundError as exc:
        head += f"Обложка: {exc}\n"
    if path:
        tg.notify_editor(f"Обложка {issue['id']}", photo_path=path)
    tg.notify_editor(head + "\n" + body + quiz + tail)
    if issue.get("промт_иллюстрации") and not issue.get("иллюстрация"):
        tg.notify_editor(f"Промт для гравюры {issue['id']} (Gemini / Nano Banana). Готовую картинку назовите "
                         f"{issue['id']}.jpg и загрузите в папку images/ — она подставится сама.\n\n"
                         + issue["промт_иллюстрации"])


def attach_image(issue: dict) -> dict:
    """Если в images/ есть файл с номером выпуска, а в таблице картинки нет — подставляет её."""
    if issue.get("иллюстрация"):
        return issue
    name = find_image(issue["id"])
    if not name:
        return issue
    origin = "карта" if any(w in name.lower() for w in ("map", "karta", "карта")) else "нейросеть"
    if issue.get("_row"):
        sheets.update("issues", issue["_row"], {"иллюстрация": name, "происхождение": issue.get("происхождение") or origin})
    return {**issue, "иллюстрация": name, "происхождение": issue.get("происхождение") or origin}
