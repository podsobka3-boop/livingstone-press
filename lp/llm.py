"""Вызовы языковой модели (Claude API) с разбором JSON-ответа."""
import json
import re

import anthropic

from .config import SETTINGS, secret

_client = None


def client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=secret("ANTHROPIC_API_KEY"))
    return _client


def ask_json(system: str, user: str, model_key: str, temperature: float):
    """Просит модель ответить JSON-ом внутри <json>…</json> и разбирает его."""
    model = SETTINGS["llm"][model_key]
    params = dict(
        model=model,
        max_tokens=SETTINGS["llm"]["max_tokens"],
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    try:
        resp = client().messages.create(temperature=temperature, **params)
    except anthropic.BadRequestError as exc:
        if "temperature" not in str(exc).lower():
            raise
        resp = client().messages.create(**params)  # модель не принимает temperature
    text = "".join(block.text for block in resp.content if getattr(block, "type", "") == "text")
    usage = getattr(resp, "usage", None)
    tokens = f"{getattr(usage, 'input_tokens', '?')}→{getattr(usage, 'output_tokens', '?')}"
    return parse_json(text), model, tokens


def parse_json(text: str):
    match = re.search(r"<json>(.*?)</json>", text, re.S)
    raw = match.group(1) if match else text
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.M).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start = min([i for i in (raw.find("{"), raw.find("[")) if i >= 0], default=-1)
        end = max(raw.rfind("}"), raw.rfind("]"))
        if start >= 0 and end > start:
            return json.loads(raw[start:end + 1])
        raise ValueError("Модель вернула не JSON: " + text[:300])
