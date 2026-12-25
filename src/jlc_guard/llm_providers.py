"""Multi-provider LLM adapter supporting DeepSeek, Qwen, GLM, Kimi, MiniMax, Ling, OpenAI, Claude, Gemini, Ollama, OpenAI-compatible gateways, and offline mock."""

from __future__ import annotations

import json
import os
import time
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
    "glm": ProviderSpec(
        name="glm",
        protocol="openai",
        base_url="https://open.bigmodel.cn/api/paas/v4/chat/completions",
        env_key="ZHIPU_API_KEY",
        default_model="glm-4-plus",
        label="智谱 GLM",
    ),
    "kimi": ProviderSpec(
        name="kimi",
        protocol="openai",
        base_url="https://api.moonshot.cn/v1/chat/completions",
        env_key="MOONSHOT_API_KEY",
        default_model="kimi-k2-0905-preview",
        label="月之暗面 Kimi",
    ),
    "minimax": ProviderSpec(
        name="minimax",
        protocol="openai",
        base_url="https://api.minimax.chat/v1/chat/completions",
        env_key="MINIMAX_API_KEY",
        default_model="MiniMax-Text-01",
        label="MiniMax",
    ),
    "ling": ProviderSpec(
        name="ling",
        protocol="openai",
        base_url="https://maas-api.antdigital.com/v1/chat/completions",
        env_key="ANT_MAAS_API_KEY",
        default_model="ling-3.2-air",
        label="蚂蚁百灵 Ling",
    ),
    "openai": ProviderSpec(
        name="openai",
        protocol="openai",
        base_url="https://api.openai.com/v1/chat/completions",
        env_key="OPENAI_API_KEY",
        default_model="gpt-4o-mini",
        label="OpenAI",
    ),
    "openai_compat": ProviderSpec(
        name="openai_compat",
        protocol="openai",
        base_url="https://api.openai.com/v1/chat/completions",
        env_key="OPENAI_COMPAT_API_KEY",
        default_model="gpt-4o-mini",
        label="OpenAI 兼容聚合网关",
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

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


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


def _normalize_openai_url(url: str) -> str:
    """Normalize base URLs like `https://host/v1` to `https://host/v1/chat/completions`."""
    clean = url.strip().rstrip("/")
    if not clean:
        return clean
    if clean.endswith("/chat/completions"):
        return clean
    if clean.endswith(("/v1", "/v4", "/compatible-mode/v1")):
        return f"{clean}/chat/completions"
    return clean


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout: int = 90,
    retries: int = 1,
) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    last_err: LLMProviderError | None = None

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
            last_err = LLMProviderError(f"HTTP {exc.code}: {body[:400]}", status_code=exc.code)
            if exc.code in {429, 500, 502, 503, 504} and attempt < retries:
                time.sleep(1.0)
                continue
            raise last_err from exc
        except urllib.error.URLError as exc:
            last_err = LLMProviderError(f"网络连接失败: {exc.reason}")
            if attempt < retries:
                time.sleep(0.5)
                continue
            raise last_err from exc
        except TimeoutError as exc:
            last_err = LLMProviderError(f"模型请求超时（>{timeout}s）")
            if attempt < retries:
                continue
            raise last_err from exc
        except json.JSONDecodeError as exc:
            raise LLMProviderError(f"模型响应不是合法 JSON: {exc}") from exc

    raise last_err or LLMProviderError("模型调用失败。")


def _extract_usage(protocol: str, resp: dict[str, Any]) -> dict[str, Any]:
    usage = resp.get("usage")
    if protocol == "openai" and isinstance(usage, dict):
        comp_details = usage.get("completion_tokens_details")
        reasoning_tokens = (
            int(comp_details.get("reasoning_tokens") or 0)
            if isinstance(comp_details, dict)
            else 0
        )
        out: dict[str, Any] = {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
            "reasoning_tokens": reasoning_tokens,
            "total_tokens": int(usage.get("total_tokens") or 0),
        }
        if isinstance(usage.get("cost"), (int, float)):
            out["cost"] = float(usage["cost"])
        return out
    if protocol == "anthropic" and isinstance(usage, dict):
        inp = int(usage.get("input_tokens") or 0)
        out_t = int(usage.get("output_tokens") or 0)
        return {
            "prompt_tokens": inp,
            "completion_tokens": out_t,
            "reasoning_tokens": 0,
            "total_tokens": inp + out_t,
        }
    if protocol == "gemini":
        meta = resp.get("usageMetadata")
        if isinstance(meta, dict):
            return {
                "prompt_tokens": int(meta.get("promptTokenCount") or 0),
                "completion_tokens": int(meta.get("candidatesTokenCount") or 0),
                "reasoning_tokens": int(meta.get("thoughtsTokenCount") or 0),
                "total_tokens": int(meta.get("totalTokenCount") or 0),
            }
    return {"prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0}


def _extract_content(protocol: str, resp: dict[str, Any]) -> tuple[str, str]:
    """Return `(content, reasoning_content)` for a provider response."""
    try:
        if protocol == "openai":
            choices = resp.get("choices")
            if not isinstance(choices, list) or not choices:
                raise LLMProviderError("OpenAI 兼容响应缺少 choices。")
            msg = choices[0].get("message")
            if not isinstance(msg, dict):
                raise LLMProviderError("OpenAI 兼容响应缺少 message 对象。")
            raw_content = msg.get("content")
            reasoning = str(msg.get("reasoning_content") or "")
            if isinstance(raw_content, list):
                # Some gateways return content blocks list
                text_parts = [
                    str(item.get("text", ""))
                    for item in raw_content
                    if isinstance(item, dict) and item.get("type") in {"text", "output_text"}
                ]
                content = "\n".join(text_parts)
            elif raw_content is None:
                content = ""
            elif isinstance(raw_content, str):
                content = raw_content
            else:
                raise LLMProviderError("OpenAI 兼容响应 message.content 不是字符串。")
            if not content.strip() and not reasoning.strip():
                raise LLMProviderError("OpenAI 兼容响应返回了空的 content。")
            return content, reasoning

        if protocol == "anthropic":
            blocks = resp.get("content")
            if not isinstance(blocks, list) or not blocks:
                raise LLMProviderError("Anthropic 响应缺少 content 块。")
            text = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
            reasoning = "\n".join(
                b.get("thinking", "") for b in blocks if isinstance(b, dict) and b.get("type") == "thinking"
            )
            if not text:
                raise LLMProviderError("Anthropic 响应未包含文本内容。")
            return text, reasoning

        if protocol == "gemini":
            candidates = resp.get("candidates")
            if not isinstance(candidates, list) or not candidates:
                raise LLMProviderError("Gemini 响应缺少 candidates（可能被安全策略拦截）。")
            parts = candidates[0]["content"]["parts"]
            text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict) and "text" in p)
            if not text:
                raise LLMProviderError("Gemini 响应未包含文本内容。")
            return text, ""
    except LLMProviderError:
        raise
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise LLMProviderError(f"解析 {protocol} 响应失败: {exc}") from exc

    raise LLMProviderError(f"未实现的协议类型: {protocol}")


def _is_temperature_rejection(exc: LLMProviderError) -> bool:
    if exc.status_code not in {400, 422}:
        return False
    msg = str(exc).lower()
    return "temperature" in msg


def complete_messages(
    provider: str,
    messages: list[dict[str, str]],
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout: int = 90,
    temperature: float | None = 0.2,
    max_tokens: int | None = None,
) -> dict[str, Any]:
    """Send a multi-turn message list across supported LLM protocols with telemetry and compatibility retries."""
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
            "reasoning_content": "",
            "latency_ms": 0,
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0},
            "temperature_adjusted": False,
        }

    resolved_key = api_key or (os.environ.get(spec.env_key) if spec.env_key else "") or ""
    if spec.name != "ollama" and not resolved_key:
        raise LLMProviderError(
            f"未配置 {spec.label} 的 API Key，请先设置环境变量 `{spec.env_key}`，或使用 `--provider mock` 离线运行。"
        )

    t0 = time.perf_counter()

    if spec.protocol == "openai":
        endpoint = _normalize_openai_url(url)
        headers = {"Authorization": f"Bearer {resolved_key or 'ollama'}"}
        payload: dict[str, Any] = {
            "model": chosen_model,
            "messages": messages,
        }
        if temperature is not None:
            payload["temperature"] = temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        temperature_adjusted = False
        try:
            resp = _http_post_json(endpoint, payload, headers, timeout=timeout)
        except LLMProviderError as exc:
            # Reasoning models like Kimi K2.5/K3.1 & OpenAI o-series reject non-1 temperature with HTTP 400/422.
            if "temperature" in payload and _is_temperature_rejection(exc):
                retry_payload = dict(payload)
                if "only 1" in str(exc).lower():
                    retry_payload["temperature"] = 1
                else:
                    retry_payload.pop("temperature", None)
                resp = _http_post_json(endpoint, retry_payload, headers, timeout=timeout)
                temperature_adjusted = True
            else:
                raise

        content, reasoning = _extract_content("openai", resp)
        return {
            "provider": spec.name,
            "model": chosen_model,
            "live_llm": True,
            "content": content,
            "reasoning_content": reasoning,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "usage": _extract_usage("openai", resp),
            "temperature_adjusted": temperature_adjusted,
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
            "max_tokens": max_tokens or 2048,
            "system": system_prompt,
            "messages": conv,
        }
        resp = _http_post_json(url, payload, headers, timeout=timeout)
        content, reasoning = _extract_content("anthropic", resp)
        return {
            "provider": spec.name,
            "model": chosen_model,
            "live_llm": True,
            "content": content,
            "reasoning_content": reasoning,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "usage": _extract_usage("anthropic", resp),
            "temperature_adjusted": False,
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
        gen_cfg: dict[str, Any] = {}
        if temperature is not None:
            gen_cfg["temperature"] = temperature
        if max_tokens is not None:
            gen_cfg["maxOutputTokens"] = max_tokens
        payload = {
            "contents": gemini_contents,
            "generationConfig": gen_cfg or {"temperature": 0.2},
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
        resp = _http_post_json(endpoint, payload, {}, timeout=timeout)
        content, reasoning = _extract_content("gemini", resp)
        return {
            "provider": spec.name,
            "model": chosen_model,
            "live_llm": True,
            "content": content,
            "reasoning_content": reasoning,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
            "usage": _extract_usage("gemini", resp),
            "temperature_adjusted": False,
        }

    raise LLMProviderError(f"未实现的协议类型: {spec.protocol}")


def complete_chat(
    provider: str,
    system_prompt: str,
    user_prompt: str,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout: int = 90,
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
