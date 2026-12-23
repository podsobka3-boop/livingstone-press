"""База редакции в Google-таблице: по листу на сущность."""
import json
import time

import gspread
from google.oauth2.service_account import Credentials

from .config import SETTINGS, secret

TABS = SETTINGS["sheet_tabs"]

HEADERS = {
    "sources": ["id", "название", "тип", "уровень", "ссылка", "лицензия", "год", "фрагментов", "получено"],
    "facts": [
        "id", "эпизод", "утверждение", "дата", "стиль_даты", "место", "участники",
        "фрагмент_id", "источник", "уровень", "выдержка", "расхождение",
        "статус", "формулировка", "комментарий_редактора", "создал", "создано",
    ],
    "issues": [
        "id", "рубрика", "эпизод", "след_эпизод", "зависит_от", "решает", "викторина", "опрос_часов",
        "выход", "бриф",
        "заголовок", "текст", "вопрос", "варианты", "верный", "пояснение",
        "иллюстрация", "происхождение", "подпись_источника", "промт_иллюстрации",
        "статус", "проверки", "попыток", "комментарий_редактора",
        "message_id", "poll_message_id", "ссылка", "опубликовано", "закрыть_опрос",
        "напоминание", "просмотры", "реакции", "репосты", "снимок_сводки",
    ],
    "votes": ["выпуск", "вопрос", "вариант", "голосов", "доля", "верный", "всего", "закрыто"],
    "journal": ["время", "сервис", "объект", "событие", "результат", "детали"],
    "summary": ["метрика", "значение", "пояснение", "обновлено"],
}

_book = None
_ws_cache: dict = {}
_header_cache: dict = {}


def _retry(fn, *args, codes=(429, 500, 502, 503), **kwargs):
    """Лимит Google — 60 чтений и 60 записей в минуту. При отказе ждём и повторяем."""
    for wait in (5, 15, 30, 45, None):
        try:
            return fn(*args, **kwargs)
        except gspread.exceptions.APIError as exc:
            code = getattr(getattr(exc, "response", None), "status_code", None)
            if wait is None or code not in codes:
                raise
            print(f"[sheets] Google ответил {code}, повтор через {wait} с", flush=True)
            time.sleep(wait)


def _header(key: str) -> list[str]:
    if key not in _header_cache:
        _header_cache[key] = _retry(ws(key).row_values, 1)
    return _header_cache[key]


def book():
    global _book
    if _book is None:
        info = json.loads(secret("GOOGLE_SERVICE_ACCOUNT_JSON"))
        creds = Credentials.from_service_account_info(
            info, scopes=["https://www.googleapis.com/auth/spreadsheets"]
        )
        _book = _retry(gspread.authorize(creds).open_by_key, secret("SHEET_ID"))
    return _book


def ws(key: str):
    if key in _ws_cache:
        return _ws_cache[key]
    title = TABS[key]
    try:
        _ws_cache[key] = _retry(book().worksheet, title)
        return _ws_cache[key]
    except gspread.WorksheetNotFound:
        sheet = book().add_worksheet(title=title, rows=500, cols=len(HEADERS[key]) + 2)
        sheet.update([HEADERS[key]], "A1")
        sheet.freeze(rows=1)
        return sheet


def ensure_structure():
    """Создаёт листы и шапки, дописывает недостающие колонки."""
    _header_cache.clear()
    for key, header in HEADERS.items():
        sheet = ws(key)
        current = sheet.row_values(1)
        if current[: len(header)] != header:
            missing = [h for h in header if h not in current]
            if not current:
                sheet.update([header], "A1")
            elif missing:
                sheet.update([current + missing], "A1")
        sheet.freeze(rows=1)
    # убираем пустой лист по умолчанию
    for s in book().worksheets():
        if s.title in ("Sheet1", "Лист1") and len(book().worksheets()) > 1:
            book().del_worksheet(s)


def rows(key: str) -> list[dict]:
    """Все строки листа как словари; в '_row' — номер строки в таблице."""
    sheet = ws(key)
    values = _retry(sheet.get_all_values)
    if not values:
        return []
    header = values[0]
    out = []
    for i, row in enumerate(values[1:], start=2):
        if not any(cell.strip() for cell in row):
            continue
        item = {h: (row[j] if j < len(row) else "") for j, h in enumerate(header)}
        item["_row"] = i
        out.append(item)
    return out


def append(key: str, items: list[dict]):
    if not items:
        return
    sheet = ws(key)
    header = _header(key)
    data = [[_cell(item.get(h, "")) for h in header] for item in items]
    # после 5xx неизвестно, записалась ли строка, поэтому повторяем только отказ по лимиту
    _retry(sheet.append_rows, data, value_input_option="RAW", codes=(429,))


def update(key: str, row_number: int, changes: dict):
    """Обновляет ячейки одной строки по названиям колонок."""
    sheet = ws(key)
    header = _header(key)
    cells = []
    for name, value in changes.items():
        if name not in header:
            continue
        cells.append(gspread.Cell(row_number, header.index(name) + 1, _cell(value)))
    if cells:
        _retry(sheet.update_cells, cells, value_input_option="RAW")


def find(key: str, column: str, value: str) -> dict | None:
    for item in rows(key):
        if item.get(column, "").strip() == value:
            return item
    return None


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "\n".join(str(v) for v in value)
    return str(value)
