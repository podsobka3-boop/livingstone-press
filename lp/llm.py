"""Вызовы языковой модели (Claude API). Ответ берём через вызов инструмента со схемой —
API возвращает уже разобранный JSON, без ручного парсинга текста."""
import json
import re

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
        "image_scene": {"type": "string"},
        "quiz": {
            "type": "object",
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


def _strict(schema):
    """Для структурированного вывода: все поля обязательны, лишних нет."""
    if schema.get("type") == "object":
        schema = dict(schema, additionalProperties=False,
                      required=list(schema["properties"].keys()),
                      properties={k: _strict(v) for k, v in schema["properties"].items()})
    elif schema.get("type") == "array":
        schema = dict(schema, items=_strict(schema["items"]))
    return schema


def ask_json(system: str, user: str, model_key: str, temperature: float = 0.0):
    """Возвращает (данные, модель, токены). temperature оставлен для совместимости вызовов."""
    model = SETTINGS["llm"][model_key]
    schema = _strict(FACTS_SCHEMA if model_key == "model_facts" else DRAFT_SCHEMA)
    params = dict(model=model, max_tokens=SETTINGS["llm"]["max_tokens"], system=system,
                  messages=[{"role": "user", "content": user}])
    try:
        resp = client().messages.create(output_config={"format": {"type": "json_schema", "schema": schema}}, **params)
        structured = True
    except anthropic.BadRequestError as exc:
        print(f"[llm] структурированный вывод недоступен ({exc}); прошу JSON текстом", flush=True)
        params["system"] = system + "\n\nОтвет — только JSON по схеме, без пояснений:\n" + json.dumps(schema, ensure_ascii=False)
        resp = client().messages.create(**params)
        structured = False
    if resp.stop_reason == "max_tokens":
        raise ValueError("ответ модели обрезан по лимиту токенов")
    text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
    try:
        data = json.loads(text) if structured else parse_json(text)
    except (ValueError, json.JSONDecodeError):
        data = parse_json(text)
    tokens = f"{resp.usage.input_tokens}→{resp.usage.output_tokens}"
    if model_key == "model_facts":
        data = data.get("facts", []) if isinstance(data, dict) else data
    else:
        quiz = data.get("quiz")
        if isinstance(quiz, dict) and not (quiz.get("question") or "").strip():
            data["quiz"] = None
    return data, model, tokens


def parse_json(text: str):
    raw = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start = min([i for i in (raw.find("{"), raw.find("[")) if i >= 0], default=-1)
        end = max(raw.rfind("}"), raw.rfind("]"))
        if start >= 0 and end > start:
            return json.loads(raw[start:end + 1])
        raise
