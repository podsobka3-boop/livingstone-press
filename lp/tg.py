"""Telegram Bot API: только то, что нужно конвейеру."""
import json
import time

import requests

from .config import secret

API = "https://api.telegram.org/bot{token}/{method}"


class TelegramError(RuntimeError):
    pass


def call(method: str, files=None, retries: int = 1, **params):
    url = API.format(token=secret("TELEGRAM_BOT_TOKEN"), method=method)
    data = {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
            for k, v in params.items() if v is not None}
    last = None
    for attempt in range(retries + 1):
        try:
            resp = requests.post(url, data=data, files=files, timeout=60)
            body = resp.json()
        except (requests.RequestException, ValueError) as exc:
            last = TelegramError(f"{method}: сеть или ответ не JSON: {exc}")
        else:
            if body.get("ok"):
                return body["result"]
            if resp.status_code == 429:
                time.sleep(int(body.get("parameters", {}).get("retry_after", 5)))
                last = TelegramError(f"{method}: 429 {body.get('description')}")
                continue
            raise TelegramError(f"{method}: {body.get('description')}")
        time.sleep(3)
    raise last


def channel() -> str:
    return secret("TELEGRAM_CHANNEL")


def editor_chat() -> str | None:
    return secret("EDITOR_CHAT_ID", required=False)


def notify_editor(text: str, photo_path=None):
    chat = editor_chat()
    if not chat:
        print("[tg] EDITOR_CHAT_ID не задан, уведомление только в журнал:\n" + text, flush=True)
        return None
    if photo_path:
        with open(photo_path, "rb") as f:
            return call("sendPhoto", files={"photo": f}, chat_id=chat, caption=text[:1024])
    return call("sendMessage", chat_id=chat, text=text[:4096], disable_web_page_preview=True)


def channel_link(message_id) -> str:
    username = channel().lstrip("@")
    return f"https://t.me/{username}/{message_id}"
