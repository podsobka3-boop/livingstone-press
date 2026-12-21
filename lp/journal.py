"""Журнал: каждый запуск каждого сервиса пишет, что взял, что сделал, что не вышло."""
from . import sheets
from .config import fmt_when, now


def log(service: str, obj: str, event: str, result: str = "ок", details: str = ""):
    line = f"[{service}] {obj}: {event} → {result}" + (f" ({details})" if details else "")
    print(line, flush=True)
    try:
        sheets.append("journal", [{
            "время": fmt_when(now()),
            "сервис": service,
            "объект": obj,
            "событие": event,
            "результат": result,
            "детали": details[:1500],
        }])
    except Exception as exc:  # журнал не должен ронять конвейер
        print(f"[journal] не удалось записать в таблицу: {exc}", flush=True)
