"""Автоматические проверки черновика: длина, викторина, цифры против факт-листа,
стоп-лист, пометка вымысла, эмодзи. Возвращают список проблем; пустой список = прошёл."""
import re

from .config import SETTINGS, STOPLIST

L = SETTINGS["limits"]
FICTION = "а_если_бы"
QUIZ_RUBRICS = {"завязка", "случилось", "утка"}
FACT_RUBRICS = {"завязка", "случилось", "карта", "утка"}

EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF\U00002B00-\U00002BFF]"
)
NUM_RE = re.compile(r"\d+")


def caption_line(issue: dict) -> str:
    origin = (issue.get("происхождение") or "").strip().lower()
    if not issue.get("иллюстрация"):
        return ""
    if origin == "карта":
        return SETTINGS["map_caption"]
    if origin == "архив":
        return SETTINGS["archive_caption_prefix"] + (issue.get("подпись_источника") or "архив эпохи")
    return SETTINGS["illustration_caption"]


def full_post(issue: dict) -> str:
    """Текст, который уйдёт в канал: заголовок, текст, подпись иллюстрации."""
    parts = [f"<b>{_html(issue['заголовок'].strip())}</b>", _html(issue["текст"].strip())]
    cap = caption_line(issue)
    if cap:
        parts.append(f"<i>{_html(cap)}</i>")
    return "\n\n".join(p for p in parts if p)


def visible_length(issue: dict) -> int:
    return len(re.sub(r"<[^>]+>", "", full_post(issue)))


def _html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def options_list(issue: dict) -> list[str]:
    return [o.strip() for o in (issue.get("варианты") or "").split("\n") if o.strip()]


def allowed_numbers(sources_text: str, year_now: int) -> set[str]:
    nums = set(NUM_RE.findall(sources_text))
    for n in list(nums):
        if len(n) == 4 and 1800 <= int(n) <= 1930:
            nums.add(str(year_now - int(n)))          # «115 лет назад»
            nums.add(n[2:])                           # «1910-го» → «10-го» встречается редко, но бывает
    return nums


def check(issue: dict, facts: list[dict], extra_allowed: str = "", year_now: int = 2026) -> list[str]:
    problems = []
    rubric = issue["рубрика"]
    title, text = issue.get("заголовок", "").strip(), issue.get("текст", "").strip()

    # 1. Длина
    if not title:
        problems.append("нет заголовка")
    length = visible_length(issue)
    if length > 1024:
        problems.append(f"пост длиннее лимита подписи к фото: {length} > 1024 знаков с заголовком и подписью")
    if len(text) > L["post_max_chars"]:
        problems.append(f"текст {len(text)} знаков, лимит {L['post_max_chars']}")
    if len(text) < L["post_min_chars"]:
        problems.append(f"текст слишком короткий: {len(text)} знаков, минимум {L['post_min_chars']}")

    # 2. Факт и вымысел
    if rubric == FICTION:
        if not text.startswith("⚠ Это вымысел"):
            problems.append("вымысел не начинается строкой «⚠ Это вымысел»")
        if "А теперь факт" not in text:
            problems.append("в конце вымысла нет возврата к факту «А теперь факт: …»")
    elif "вымысел" in text.lower() and rubric in FACT_RUBRICS:
        problems.append("в фактической рубрике встречается пометка вымысла")

    # 3. Викторина
    if rubric in QUIZ_RUBRICS:
        q, opts = issue.get("вопрос", "").strip(), options_list(issue)
        expl = issue.get("пояснение", "").strip()
        if not q:
            problems.append("нет вопроса викторины")
        elif len(q) > L["quiz_question_max"]:
            problems.append(f"вопрос длиннее {L['quiz_question_max']} знаков")
        if len(opts) != L["quiz_options_count"]:
            problems.append(f"вариантов {len(opts)}, нужно {L['quiz_options_count']}")
        for o in opts:
            if len(o) > L["quiz_option_max"]:
                problems.append(f"вариант длиннее {L['quiz_option_max']} знаков: «{o[:40]}…»")
        if len(set(o.lower() for o in opts)) != len(opts):
            problems.append("варианты повторяются")
        try:
            correct = int(str(issue.get("верный", "")).strip())
            if not 1 <= correct <= len(opts):
                raise ValueError
        except ValueError:
            problems.append("не указан номер верного варианта")
        if not expl:
            problems.append("нет пояснения после ответа")
        elif len(expl) > L["quiz_explanation_max"]:
            problems.append(f"пояснение {len(expl)} знаков, лимит {L['quiz_explanation_max']}")

    # 4. Цифры — только из проверенного факт-листа (в вымысле — только в возврате к факту)
    fact_text = " ".join(
        " ".join([f.get("утверждение", ""), f.get("дата", ""), f.get("формулировка", ""), f.get("выдержка", "")])
        for f in facts
    ) + " " + extra_allowed
    allowed = allowed_numbers(fact_text, year_now)
    checked = text
    if rubric == FICTION:
        checked = text.split("А теперь факт", 1)[1] if "А теперь факт" in text else ""
    checked = " ".join([title if rubric != FICTION else "", checked,
                        issue.get("пояснение", ""), issue.get("вопрос", ""), "\n".join(options_list(issue))])
    unknown = sorted({n for n in NUM_RE.findall(checked) if n not in allowed and not (len(n) == 1 and n in "1234")})
    if unknown:
        problems.append("цифры не подтверждены факт-листом: " + ", ".join(unknown[:10]))

    # 5. Стоп-лист
    everything = " ".join([title, text, issue.get("вопрос", ""), issue.get("пояснение", ""),
                           " ".join(options_list(issue))])
    low = everything.lower()
    for group, phrases in STOPLIST["phrases"].items():
        for p in phrases:
            if re.search(r"(?<![а-яёa-z])" + re.escape(p.lower()), low):
                problems.append(f"стоп-лист ({group}): «{p}»")
    for word in STOPLIST["needs_meta_disclaimer"]:
        if word in low and "запрещ" not in low:
            problems.append(f"упоминание «{word}» без пометки о запрете в РФ")

    # 6. Эмодзи
    found = EMOJI_RE.findall(everything)
    bad = {ch for ch in found if ch not in STOPLIST["allowed_emoji"]}
    if bad:
        problems.append("эмодзи не из навигационного набора: " + " ".join(sorted(bad)))
    in_text = [ch for ch in EMOJI_RE.findall(text) if ch != "✔"]
    if len(in_text) > STOPLIST.get("max_emoji_per_post", 5):
        problems.append(f"эмодзи в тексте {len(in_text)}, не больше {STOPLIST.get('max_emoji_per_post', 5)}")
    if EMOJI_RE.search(title + " ".join(options_list(issue))):
        problems.append("эмодзи в заголовке или вариантах викторины")
    return problems
