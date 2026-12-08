"""A thin client for the Anthropic Messages API, over `requests` so there is no extra dependency.

Set ANTHROPIC_API_KEY (environment or `.env`). OZYN_MODEL picks the model. Tests replace `create` with a fake.
"""

import time

import requests

from agent.config import load_env, settings

load_env()

API_URL = "https://api.anthropic.com/v1/messages"
RETRY_STATUS = {408, 429, 500, 502, 503, 504, 529}
_sleep = time.sleep  # tests replace this


class LLMError(RuntimeError):
    pass


def create(system, messages, tools=None, tool_choice=None, max_tokens=1500, model=None):
    """One Messages API call. Returns the response JSON."""
    config = settings()
    key = config.api_key
    if not key:
        raise LLMError("ANTHROPIC_API_KEY is not set. Put it in .env (see .env.example).")
    body = {"model": model or config.model, "max_tokens": max_tokens, "system": system, "messages": messages}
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
        if attempt < 4:
            _sleep(min(2 ** attempt, 20))
    raise LLMError(f"model call failed: {last}")


def structured(system, prompt, name, description, schema, model=None):
    """Asks the model to fill in `schema` and returns the filled-in object."""
    # Current models refuse a forced tool_choice ("tool"/"any"), so the prompt names the tool instead.
    response = create(
        f"{system}\n\nAnswer only by calling the {name} tool.",
        [{"role": "user", "content": prompt}],
        tools=[{"name": name, "description": description, "input_schema": schema}],
        tool_choice={"type": "auto", "disable_parallel_tool_use": True},
        max_tokens=800,
        model=model or settings().fast_model,
    )
    for block in response.get("content", []):
        if block.get("type") == "tool_use":
            return block["input"]
    raise LLMError(f"model did not fill in {name}")


def text(system, prompt, model=None, max_tokens=300):
    response = create(system, [{"role": "user", "content": prompt}], max_tokens=max_tokens, model=model or settings().fast_model)
    return "".join(b.get("text", "") for b in response.get("content", []) if b.get("type") == "text").strip()
