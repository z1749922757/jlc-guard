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
    """Raised when calling or parsing an external LLM provider fails."""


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


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout: int = 45,
    retries: int = 1,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    last_err: Exception | None = None

    for attempt in range(retries + 1):
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json", **headers},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                raise LLMProviderError("模型接口返回了非 JSON 对象响应。")
            return parsed
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            last_err = LLMProviderError(f"HTTP {exc.code}: {body[:400]}")
            if exc.code in {429, 500, 502, 503, 504} and attempt < retries:
                continue
            raise last_err from exc
        except urllib.error.URLError as exc:
            last_err = LLMProviderError(f"网络连接失败: {exc.reason}")
            if attempt < retries:
                continue
            raise last_err from exc
        except json.JSONDecodeError as exc:
            raise LLMProviderError(f"模型响应不是合法 JSON: {exc}") from exc

    raise last_err or LLMProviderError("模型调用失败。")


def _extract_content(protocol: str, resp: dict[str, Any]) -> str:
    try:
        if protocol == "openai":
            choices = resp.get("choices")
            if not isinstance(choices, list) or not choices:
                raise LLMProviderError("OpenAI 兼容响应缺少 choices。")
            content = choices[0]["message"]["content"]
            if not isinstance(content, str):
                raise LLMProviderError("OpenAI 兼容响应 message.content 不是字符串。")
            return content

        if protocol == "anthropic":
            blocks = resp.get("content")
            if not isinstance(blocks, list) or not blocks:
                raise LLMProviderError("Anthropic 响应缺少 content 块。")
            text = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
            if not text:
                raise LLMProviderError("Anthropic 响应未包含文本内容。")
            return text

        if protocol == "gemini":
            candidates = resp.get("candidates")
            if not isinstance(candidates, list) or not candidates:
                raise LLMProviderError("Gemini 响应缺少 candidates（可能被安全策略拦截）。")
            parts = candidates[0]["content"]["parts"]
            text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p)
            if not text:
                raise LLMProviderError("Gemini 响应未包含文本内容。")
            return text
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise LLMProviderError(f"解析 {protocol} 响应失败: {exc}") from exc

    raise LLMProviderError(f"未实现的协议类型: {protocol}")


def complete_messages(
    provider: str,
    messages: list[dict[str, str]],
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout: int = 45,
) -> dict[str, Any]:
    """Send a multi-turn message list across supported LLM protocols."""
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
            "messages": messages,
        }
        resp = _http_post_json(url, payload, headers, timeout=timeout)
        return {
            "provider": spec.name,
            "model": chosen_model,
            "live_llm": True,
            "content": _extract_content("openai", resp),
        }

    system_parts = [m["content"] for m in messages if m.get("role") == "system"]
    system_prompt = "\n\n".join(system_parts)
    conv = [m for m in messages if m.get("role") in {"user", "assistant"}]

    if spec.protocol == "anthropic":
        headers = {
            "x-api-key": resolved_key,
            "anthropic-version": "2023-06-01",
        }
        payload = {
            "model": chosen_model,
            "max_tokens": 1200,
            "system": system_prompt,
            "messages": conv,
        }
        resp = _http_post_json(url, payload, headers, timeout=timeout)
        return {
            "provider": spec.name,
            "model": chosen_model,
            "live_llm": True,
            "content": _extract_content("anthropic", resp),
        }

    if spec.protocol == "gemini":
        endpoint = f"{url.rstrip('/')}/{chosen_model}:generateContent?key={resolved_key}"
        gemini_contents = [
            {
                "role": "model" if m["role"] == "assistant" else "user",
                "parts": [{"text": m["content"]}],
            }
            for m in conv
        ]
        payload = {
            "contents": gemini_contents,
            "generationConfig": {"temperature": 0.2},
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        resp = _http_post_json(endpoint, payload, {}, timeout=timeout)
        return {
            "provider": spec.name,
            "model": chosen_model,
            "live_llm": True,
            "content": _extract_content("gemini", resp),
        }

    raise LLMProviderError(f"未实现的协议类型: {spec.protocol}")


def complete_chat(
    provider: str,
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout: int = 45,
) -> dict[str, Any]:
    """Send a single-turn chat completion request across supported LLM protocols."""
    return complete_messages(
        provider=provider,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        model=model,
        base_url=base_url,
        api_key=api_key,
        timeout=timeout,
    )
