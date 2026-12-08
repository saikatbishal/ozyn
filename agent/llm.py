"""A thin client for the Anthropic Messages API, over `requests` so there is no extra dependency.

Set ANTHROPIC_API_KEY. OZYN_MODEL picks the model. Tests replace `create` with a fake.
"""

import os
import time

import requests

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = os.environ.get("OZYN_MODEL", "claude-sonnet-5-5")
FAST_MODEL = os.environ.get("OZYN_FAST_MODEL", MODEL)  # planner and reply reading; can be a smaller model
RETRY_STATUS = {408, 429, 500, 502, 503, 504, 529}


class LLMError(RuntimeError):
    pass


def create(system, messages, tools=None, tool_choice=None, max_tokens=1500, model=None):
    """One Messages API call. Returns the response JSON."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise LLMError("ANTHROPIC_API_KEY is not set")
    body = {"model": model or MODEL, "max_tokens": max_tokens, "system": system, "messages": messages}
    if tools:
        body["tools"] = tools
    if tool_choice:
        body["tool_choice"] = tool_choice
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    last = None
    for attempt in range(5):
        try:
            response = requests.post(API_URL, headers=headers, json=body, timeout=120)
        except requests.RequestException as error:
            last = str(error)
        else:
            if response.status_code == 200:
                return response.json()
            last = f"{response.status_code}: {response.text[:300]}"
            if response.status_code not in RETRY_STATUS:
                break
        time.sleep(min(2 ** attempt, 20))
    raise LLMError(f"model call failed: {last}")


def structured(system, prompt, name, description, schema, model=None):
    """Asks the model to fill in `schema` and returns the filled-in object."""
    response = create(
        system,
        [{"role": "user", "content": prompt}],
        tools=[{"name": name, "description": description, "input_schema": schema}],
        tool_choice={"type": "tool", "name": name},
        max_tokens=800,
        model=model or FAST_MODEL,
    )
    for block in response.get("content", []):
        if block.get("type") == "tool_use":
            return block["input"]
    raise LLMError(f"model did not fill in {name}")


def text(system, prompt, model=None, max_tokens=300):
    response = create(system, [{"role": "user", "content": prompt}], max_tokens=max_tokens, model=model or FAST_MODEL)
    return "".join(b.get("text", "") for b in response.get("content", []) if b.get("type") == "text").strip()
