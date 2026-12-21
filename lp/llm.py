"""Вызовы языковой модели (Claude API). Ответ берём через вызов инструмента со схемой —
API возвращает уже разобранный JSON, без ручного парсинга текста."""
import anthropic

from .config import SETTINGS, secret

_client = None

FACTS_SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim": {"type": "string"},
                    "date": {"type": "string"},
                    "place": {"type": "string"},
                    "people": {"type": "string"},
                    "fragment_id": {"type": "string"},
                    "excerpt": {"type": "string"},
                    "conflict": {"type": "boolean"},
                },
                "required": ["claim", "fragment_id", "excerpt"],
            },
        }
    },
    "required": ["facts"],
}

DRAFT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "text": {"type": "string"},
        "quiz": {
            "type": ["object", "null"],
            "properties": {
                "question": {"type": "string"},
                "options": {"type": "array", "items": {"type": "string"}},
                "correct": {"type": "integer"},
                "explanation": {"type": "string"},
            },
        },
    },
    "required": ["title", "text"],
}


def client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=secret("ANTHROPIC_API_KEY"), max_retries=3)
    return _client


def ask_json(system: str, user: str, model_key: str, temperature: float = 0.0):
    """Возвращает (данные, модель, токены). temperature оставлен для совместимости вызовов."""
    model = SETTINGS["llm"][model_key]
    schema = FACTS_SCHEMA if model_key == "model_facts" else DRAFT_SCHEMA
    tool = {"name": "submit", "description": "Сдать результат в редакцию.", "input_schema": schema}
    resp = client().messages.create(
        model=model,
        max_tokens=SETTINGS["llm"]["max_tokens"],
        system=system + "\n\nСдай результат вызовом инструмента submit.",
        messages=[{"role": "user", "content": user}],
        tools=[tool],
        tool_choice={"type": "tool", "name": "submit"},
    )
    data = next((b.input for b in resp.content if getattr(b, "type", "") == "tool_use"), None)
    if data is None:
        raise ValueError(f"модель не вызвала инструмент (stop_reason={resp.stop_reason})")
    if resp.stop_reason == "max_tokens":
        raise ValueError("ответ модели обрезан по лимиту токенов")
    usage = resp.usage
    tokens = f"{usage.input_tokens}→{usage.output_tokens}"
    if model_key == "model_facts":
        data = data.get("facts", [])
    return data, model, tokens
