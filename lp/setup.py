"""Первичная настройка: листы таблицы, план выпусков серии, поиск чата редактора."""
from . import journal, sheets, tg
from .config import fmt_when, now, series

# Факты для «Правды или утки» взяты из образца №6 ДЗ 2. Это кандидаты:
# редактор сверяет их с Museum of Hoaxes и полосой газеты и только потом ставит «проверен».
HOAX_FACTS = [
    ("В ноябре 1874 года New York Herald напечатал подробный рассказ о том, что звери сбежали из зоопарка "
     "в Центральном парке и есть жертвы", "9 ноября 1874 (сверить)"),
    ("Признание стояло в последнем абзаце: вся история — выдумка; до конца дочитали не все", ""),
    ("Автор идеи — редактор Herald Томас Коннери; он признался в 1893 году", "1893"),
    ("New York Times назвала выходку конкурента бессердечной; читатели спрашивали, нельзя ли отдать газету под суд", ""),
    ("Herald не извинился и напечатал заметку о том, что клетки в зоопарке и правда стоит укрепить", ""),
]


def run():
    sheets.ensure_structure()
    s = series()

    existing = {r["id"] for r in sheets.rows("issues")}
    new = []
    for it in s["issues"]:
        if it["id"] in existing:
            continue
        new.append({
            "id": it["id"], "рубрика": it["rubric"], "эпизод": it["episode"],
            "след_эпизод": it.get("next_episode", ""), "зависит_от": it.get("depends_on", ""),
            "решает": it.get("resolves", ""), "викторина": "да" if it.get("quiz") else "нет",
            "опрос_часов": it.get("poll_hours", ""), "выход": it["when"], "бриф": " ".join(it["brief"].split()),
            "статус": "план", "попыток": 0,
        })
    sheets.append("issues", new)

    facts = sheets.rows("facts")
    if not any(f["эпизод"] == "HOAX" for f in facts):
        sheets.append("facts", [{
            "id": f"F-HOAX-{i:03d}", "эпизод": "HOAX", "утверждение": claim, "дата": date,
            "источник": "ДЗ 2, образец №6 → сверить: Museum of Hoaxes, полоса New York Herald",
            "уровень": "B", "статус": "кандидат", "создал": "редактор (ДЗ 2)", "создано": fmt_when(now()),
        } for i, (claim, date) in enumerate(HOAX_FACTS, start=1)])

    journal.log("Настройка", "таблица", "листы и план выпусков", "ок", f"добавлено выпусков: {len(new)}")
    find_editor()


def find_editor():
    """Ищет личный чат, где редактор написал боту /start, и выводит его id."""
    me = tg.call("getMe")
    print(f"\n>>> Токен принадлежит боту @{me.get('username')}")
    updates = tg.call("getUpdates", timeout=0, allowed_updates=["message", "channel_post", "poll"])
    print(f">>> Новых событий у бота: {len(updates)}; типы: "
          f"{sorted({k for u in updates for k in u if k != 'update_id'}) or '—'}")
    chats = {}
    for u in updates:
        msg = u.get("message") or {}
        chat = msg.get("chat") or {}
        if chat.get("type") == "private":
            chats[chat["id"]] = chat.get("first_name", "") + " " + (chat.get("username") or "")
    if not chats:
        print("\n>>> Бот не видит личных сообщений. Напишите боту /start и запустите настройку ещё раз.\n")
        return
    already = tg.editor_chat()
    for cid, name in chats.items():
        print(f"\n>>> EDITOR_CHAT_ID = {cid}   ({name.strip()})\n")
        if already:
            continue  # секрет уже задан — не дублируем приветствие в чат
        tg.call("sendMessage", chat_id=cid,
                text=f"Редакция Livingstone press на связи. Ваш EDITOR_CHAT_ID: {cid}\n"
                     "Добавьте его в секреты репозитория — и сюда будут приходить превью и напоминания.")
