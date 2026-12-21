"""Сборщик обложек: шапка газеты, «уши», гравюра, подпись, заголовок.
Текст на картинку накладывает скрипт (в самой гравюре текста нет), подпись про нейросеть
ставится автоматически, чтобы её нельзя было забыть."""
from datetime import datetime

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .config import COVERS, FONTS, IMAGES

W, H = 1280, 1280
PAPER = (232, 222, 200)
INK = (42, 32, 24)
FADED = (110, 95, 80)
FICTION_BLUE = (52, 84, 140)

WEEKDAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
          "сентября", "октября", "ноября", "декабря"]
RUBRIC_LABEL = {
    "запуск": "Номер первый", "завязка": "Выпуск", "а_если_бы": "А если бы…",
    "случилось": "А случилось вот что", "утка": "Правда или утка", "карта": "Карта",
    "мастерская": "Из мастерской",
}


def _font(name, size):
    return ImageFont.truetype(str(FONTS / name), size)


def ru_date(dt: datetime) -> str:
    return f"{WEEKDAYS[dt.weekday()]}, {dt.day} {MONTHS[dt.month - 1]} {dt.year}"


def _centered(draw, y, text, font, fill=INK):
    w = draw.textlength(text, font=font)
    draw.text(((W - w) / 2, y), text, font=font, fill=fill)


def _wrap(draw, text, font, max_w):
    words, lines, cur = text.split(), [], ""
    for word in words:
        trial = (cur + " " + word).strip()
        if draw.textlength(trial, font=font) <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _ear(draw, box, text):
    x0, y0, x1, y1 = box
    draw.rectangle(box, outline=INK, width=2)
    font = _font("OldStandard-Italic.ttf", 18)
    lines = _wrap(draw, text, font, x1 - x0 - 16)
    total = len(lines) * 23
    y = y0 + (y1 - y0 - total) / 2
    for line in lines:
        w = draw.textlength(line, font=font)
        draw.text((x0 + (x1 - x0 - w) / 2, y), line, font=font, fill=INK)
        y += 23


def build(issue: dict, series_title: str, when: datetime) -> str | None:
    """Собирает обложку covers/<id>.jpg. Возвращает путь или None, если нет иллюстрации."""
    name = (issue.get("иллюстрация") or "").strip()
    if not name:
        return None
    src = IMAGES / name
    if not src.exists():
        raise FileNotFoundError(f"нет файла images/{name} в репозитории")

    rubric = issue["рубрика"]
    fiction = rubric == "а_если_бы"
    img = Image.new("RGB", (W, H), PAPER)
    d = ImageDraw.Draw(img)

    # рамка
    d.rectangle((14, 14, W - 15, H - 15), outline=INK, width=3)
    d.rectangle((24, 24, W - 25, H - 25), outline=INK, width=1)
    if fiction:
        d.rectangle((24, 24, 44, H - 25), fill=FICTION_BLUE)

    # шапка и уши
    _ear(d, (60, 46, 270, 126), "Газета, в которой читатель решает, что будет дальше")
    _ear(d, (W - 270, 46, W - 60, 126), "Цена номера — один голос")
    _centered(d, 40, "Livingstone Press", _font("UnifrakturMaguntia-Book.ttf", 84))
    d.line((60, 150, W - 60, 150), fill=INK, width=3)
    d.line((60, 156, W - 60, 156), fill=INK, width=1)
    small = _font("OldStandard-Regular.ttf", 22)
    caps = _font("OldStandard-Bold.ttf", 20)
    label = RUBRIC_LABEL.get(rubric, "")
    d.text((62, 166), f"«{series_title}» · {label}", font=small, fill=INK)
    _centered(d, 168, "ГАЗЕТА ВЕЛИКИХ ЭКСПЕДИЦИЙ", caps)
    date_text = ru_date(when)
    d.text((W - 62 - d.textlength(date_text, font=small), 166), date_text, font=small, fill=INK)
    d.line((60, 202, W - 60, 202), fill=INK, width=1)

    # гравюра
    frame = (60, 220, W - 60, 1000)
    art = Image.open(src).convert("RGB")
    art = ImageOps.fit(art, (frame[2] - frame[0], frame[3] - frame[1]), Image.LANCZOS)
    img.paste(art, (frame[0], frame[1]))
    d.rectangle(frame, outline=INK, width=2)

    # подпись под картинкой
    origin = (issue.get("происхождение") or "").strip().lower()
    if origin == "карта":
        cap = "Карта: Livingstone press, Natural Earth, маршрут схематичный"
    elif origin == "архив":
        cap = "Источник: " + (issue.get("подпись_источника") or "архив эпохи")
    else:
        cap = "Иллюстрация: нейросеть по мотивам гравюр эпохи"
    cap_font = _font("OldStandard-Italic.ttf", 18)
    d.text((frame[2] - d.textlength(cap, font=cap_font), frame[3] + 6), cap, font=cap_font, fill=FADED)

    # штамп вымысла
    if fiction:
        stamp = Image.new("RGBA", (360, 90), (0, 0, 0, 0))
        sd = ImageDraw.Draw(stamp)
        sd.rectangle((4, 4, 355, 85), outline=FICTION_BLUE + (255,), width=5)
        sf = _font("OldStandard-Bold.ttf", 44)
        tw = sd.textlength("А ЕСЛИ БЫ…", font=sf)
        sd.text(((360 - tw) / 2, 18), "А ЕСЛИ БЫ…", font=sf, fill=FICTION_BLUE + (255,))
        stamp = stamp.rotate(8, expand=True)
        img.paste(stamp, (W - 60 - stamp.width - 20, 240), stamp)

    # заголовок
    title = issue.get("заголовок", "").strip()
    for size in (64, 58, 52, 46, 40):
        hf = _font("OldStandard-Bold.ttf", size)
        lines = _wrap(d, title, hf, W - 140)
        if len(lines) <= 2:
            break
    y = 1040 + (2 - len(lines)) * size * 0.5
    for line in lines[:2]:
        _centered(d, y, line, hf)
        y += size * 1.15

    COVERS.mkdir(exist_ok=True)
    out = COVERS / f"{issue['id']}.jpg"
    img.save(out, quality=90)
    return str(out)
