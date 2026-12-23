"""Multi-provider LLM adapter supporting DeepSeek, Qwen, OpenAI, Claude, Gemini, Ollama, and offline mock."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


@dataclass
class ProviderSpec:
    name: str
    protocol: str  # "openai" | "anthropic" | "gemini" | "mock"
    base_url: str
    env_key: str
    default_model: str
    label: str


PROVIDERS: dict[str, ProviderSpec] = {
    "deepseek": ProviderSpec(
        name="deepseek",
        protocol="openai",
        base_url="https://api.deepseek.com/v1/chat/completions",
        env_key="DEEPSEEK_API_KEY",
        default_model="deepseek-chat",
        label="DeepSeek",
    ),
    "qwen": ProviderSpec(
        name="qwen",
        protocol="openai",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        env_key="DASHSCOPE_API_KEY",
        default_model="qwen-plus",
        label="通义千问 Qwen",
    ),
    "openai": ProviderSpec(
        name="openai",
        protocol="openai",
        base_url="https://api.openai.com/v1/chat/completions",
        env_key="OPENAI_API_KEY",
        default_model="gpt-4o-mini",
        label="OpenAI",
    ),
    "claude": ProviderSpec(
        name="claude",
        protocol="anthropic",
        base_url="https://api.anthropic.com/v1/messages",
        env_key="ANTHROPIC_API_KEY",
        default_model="claude-sonnet-4-20250514",
        label="Anthropic Claude",
    ),
    "gemini": ProviderSpec(
        name="gemini",
        protocol="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/models",
        env_key="GEMINI_API_KEY",
        default_model="gemini-2.5-flash",
        label="Google Gemini",
    ),
    "ollama": ProviderSpec(
        name="ollama",
        protocol="openai",
        base_url="http://localhost:11434/v1/chat/completions",
        env_key="OLLAMA_API_KEY",
        default_model="qwen2.5-coder:7b",
        label="Ollama 本地模型",
    ),
    "mock": ProviderSpec(
        name="mock",
        protocol="mock",
        base_url="",
        env_key="",
        default_model="deterministic-offline-v1",
        label="离线确定性推理引擎 (Mock)",
    ),
}


class LLMProviderError(RuntimeError):
    """Raised when calling an external LLM provider fails."""


def list_providers() -> list[dict[str, Any]]:
    result = []
    for spec in PROVIDERS.values():
        key_present = True if spec.name in {"mock", "ollama"} else bool(os.environ.get(spec.env_key))
        result.append(
            {
                "name": spec.name,
                "label": spec.label,
                "protocol": spec.protocol,
                "default_model": spec.default_model,
                "env_key": spec.env_key,
                "configured": key_present,
            }
        )
    return result


def _http_post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: int = 45) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise LLMProviderError(f"HTTP {exc.code}: {body[:400]}") from exc
    except urllib.error.URLError as exc:
        raise LLMProviderError(f"网络连接失败: {exc.reason}") from exc


def complete_chat(
    provider: str,
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout: int = 45,
) -> dict[str, Any]:
    """Send a chat completion request across supported LLM protocols."""
    key = provider.lower().strip()
    if key not in PROVIDERS:
        supported = ", ".join(PROVIDERS.keys())
        raise LLMProviderError(f"不支持的模型提供商 `{provider}`，可选值：{supported}")

    spec = PROVIDERS[key]
    chosen_model = model or spec.default_model
    url = base_url or os.environ.get(f"{key.upper()}_BASE_URL") or spec.base_url

    if spec.protocol == "mock":
        return {
            "provider": spec.name,
            "model": chosen_model,
            "live_llm": False,
            "content": "",
        }

    resolved_key = api_key or (os.environ.get(spec.env_key) if spec.env_key else "") or ""
    if spec.name != "ollama" and not resolved_key:
        raise LLMProviderError(
            f"未配置 {spec.label} 的 API Key，请先设置环境变量 `{spec.env_key}`，或使用 `--provider mock` 离线运行。"
        )

    if spec.protocol == "openai":
        headers = {"Authorization": f"Bearer {resolved_key or 'ollama'}"}
        payload = {
            "model": chosen_model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        resp = _http_post_json(url, payload, headers, timeout=timeout)
        content = resp["choices"][0]["message"]["content"]
        return {"provider": spec.name, "model": chosen_model, "live_llm": True, "content": content}

    if spec.protocol == "anthropic":
        headers = {
            "x-api-key": resolved_key,
            "anthropic-version": "2023-06-01",
        }
        payload = {
            "model": chosen_model,
            "max_tokens": 1200,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        resp = _http_post_json(url, payload, headers, timeout=timeout)
        blocks = resp.get("content", [])
        content = "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        return {"provider": spec.name, "model": chosen_model, "live_llm": True, "content": content}

    if spec.protocol == "gemini":
        endpoint = f"{url}/{chosen_model}:generateContent?key={resolved_key}"
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"temperature": 0.2},
        }
        resp = _http_post_json(endpoint, payload, {}, timeout=timeout)
        parts = resp["candidates"][0]["content"]["parts"]
        content = "\n".join(p.get("text", "") for p in parts if "text" in p)
        return {"provider": spec.name, "model": chosen_model, "live_llm": True, "content": content}

    raise LLMProviderError(f"未实现的协议类型: {spec.protocol}")
