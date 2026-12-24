"""Точка входа: python -m lp.cli <команда> [аргумент]"""
import os
import sys

from . import corpus, draft, facts, journal, publish, report, setup, sheets


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        print("Команды: setup | corpus | facts <эпизод> | draft <выпуск> | preview <выпуск> | tick | report | export")
        sys.exit(1)
    cmd, arg = sys.argv[1], (sys.argv[2] if len(sys.argv) > 2 else "")
    if cmd in ("tick", "report") and not (os.environ.get("SHEET_ID") and os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")):
        print("Таблица ещё не подключена (нет SHEET_ID / GOOGLE_SERVICE_ACCOUNT_JSON) — пропускаю.")
        return
    if cmd == "setup":
        setup.run()
    elif cmd == "corpus":
        corpus.collect()
    elif cmd == "facts":
        failed = []
        for ep in [e.strip() for e in arg.split(",") if e.strip()]:
            try:
                facts.extract(ep)
            except (Exception, SystemExit) as exc:
                failed.append(ep)
                journal.log("Экстрактор фактов", ep, "эпизод", "сбой", repr(exc))
        if failed:
            raise SystemExit(f"Не получилось для эпизодов: {', '.join(failed)} — остальные записаны")
    elif cmd in ("draft", "preview"):
        issue = sheets.find("issues", "id", arg)
        if not issue:
            raise SystemExit(f"Нет выпуска {arg} в листе «Выпуски»")
        if cmd == "draft":
            feedback = sys.argv[3] if len(sys.argv) > 3 else ""
            if feedback:
                issue["_feedback"] = feedback
            draft.generate(issue)
        else:
            draft.send_preview(issue)
    elif cmd == "tick":
        publish.run()
    elif cmd == "reset":  # вернуть выпуск в план: текст будет написан заново
        issue = sheets.find("issues", "id", arg)
        if not issue or issue.get("message_id"):
            raise SystemExit(f"{arg}: нет такого выпуска или он уже опубликован")
        sheets.ensure_structure()
        sheets.update("issues", issue["_row"], {"статус": "план", "проверки": "", "напоминание": ""})
        journal.log("Редактор", arg, "возвращён в план", "ок", sys.argv[3] if len(sys.argv) > 3 else "")
    elif cmd == "export":  # снимок таблицы в репозиторий: project/data/*.csv
        import csv
        from .config import ROOT
        out = ROOT / "project" / "data"
        out.mkdir(parents=True, exist_ok=True)
        for key, header in sheets.HEADERS.items():
            with open(out / f"{key}.csv", "w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
                w.writeheader()
                w.writerows(sheets.rows(key))
        journal.log("Экспорт", "project/data", "снимок таблицы", "ок")
    elif cmd == "replace":  # заменить невышедший выпуск новым описанием из настроек серии и сразу написать черновик
        from .config import series
        issue = sheets.find("issues", "id", arg)
        it = next((x for x in series()["issues"] if x["id"] == arg), None)
        if not issue or not it or issue.get("message_id"):
            raise SystemExit(f"{arg}: выпуска нет или он уже опубликован")
        new = {
            "рубрика": it["rubric"], "эпизод": it["episode"], "след_эпизод": it.get("next_episode", ""),
            "зависит_от": it.get("depends_on", ""), "решает": it.get("resolves", ""),
            "викторина": "да" if it.get("quiz") else "нет", "опрос_часов": it.get("poll_hours", ""),
            "выход": it["when"], "бриф": " ".join(it["brief"].split()), "статус": "в работе",
            **{k: "" for k in ("заголовок", "текст", "вопрос", "варианты", "верный", "пояснение", "иллюстрация",
                               "происхождение", "подпись_источника", "промт_иллюстрации", "проверки",
                               "комментарий_редактора", "напоминание", "снимок_сводки")},
        }
        sheets.update("issues", issue["_row"], new)
        journal.log("Редактор", arg, "выпуск заменён", "ок", it["rubric"])
        try:
            draft.generate({**issue, **{k: str(v) for k, v in new.items()}})
        except Exception:
            sheets.update("issues", issue["_row"], {"статус": "план"})
            raise
    elif cmd == "status":
        for i in sheets.rows("issues"):
            print(f"STATUS {i['id']} | {i['выход']} | {i['статус']} | img={i.get('иллюстрация','')} | {i.get('проверки','')[:80]}")
        by = {}
        for f in sheets.rows("facts"):
            by.setdefault(f["эпизод"], {}).setdefault(f["статус"].strip().lower() or "пусто", 0)
            by[f["эпизод"]][f["статус"].strip().lower() or "пусто"] += 1
        for ep, st in sorted(by.items()):
            print(f"FACTS {ep} | {st}")
        for i in sheets.rows("issues"):
            if i.get("poll_message_id"):
                print(f"POLL {i['id']} | вышел {i['опубликовано']} | закрыть {i['закрыть_опрос']}")
        for i in sheets.rows("issues"):
            if i["статус"].strip().lower() not in ("опубликован", "план", ""):
                text = (i["заголовок"] + " // " + i["текст"]).replace("\n", " / ")
                print(f"TEXT {i['id']} | опрос_часов={i.get('опрос_часов','')} | {text}")
        for r in sheets.rows("summary"):
            print(f"SUM {r['метрика']} | {r['значение']} | {r['обновлено']}")
        for v in sheets.rows("votes"):
            print(f"VOTE {v['выпуск']} | {v['вариант']} | {v['голосов']} | {v['доля']} | верный={v['верный']} | всего {v['всего']} | {v['закрыто']}")
        for r in sheets.rows("journal"):
            if r["результат"] in ("сбой", "ошибка", "стоп", "отбракован автоматически", "не прошла") or "напоминание" in r["событие"]:
                print(f"LOG {r['время']} | {r['сервис']} | {r['объект']} | {r['событие']} | {r['результат']} | {r['детали'][:160]}")
    elif cmd == "report":
        report.run()
    else:
        raise SystemExit(f"Неизвестная команда {cmd}")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as exc:
        journal.log("Конвейер", " ".join(sys.argv[1:]), "необработанная ошибка", "сбой", repr(exc))
        raise
