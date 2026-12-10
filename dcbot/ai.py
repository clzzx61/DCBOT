"""OpenAI 兼容的对话客户端（OpenAI / DeepSeek / 通义 / Ollama 通用）。"""

from __future__ import annotations

import asyncio
import logging

import httpx

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        small_model: str = "",
        timeout: float = 180.0,
        proxy: str = "",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.small_model = small_model or model
        self.timeout = timeout
        self.proxy = proxy.strip()
        self._client: httpx.AsyncClient | None = None

    async def _client_or_create(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            # trust_env=False：环境里的 NO_PROXY 常带 "127.0.0.1:*" 这类通配符，
            # httpx 解析时会当成非法端口直接抛错。需要代理时显式配 PROXY_URL。
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                trust_env=False,
                proxy=self.proxy or None,
            )
        return self._client

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1600,
        retries: int = 2,
    ) -> str:
        payload = {
            "model": model or self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        url = f"{self.base_url}/chat/completions"
        last_error: Exception | None = None
        for attempt in range(retries + 1):
            try:
                client = await self._client_or_create()
                resp = await client.post(url, json=payload, headers=headers)
                if resp.status_code >= 400:
                    raise LLMError(f"HTTP {resp.status_code}: {resp.text[:400]}")
                data = resp.json()
                content = data["choices"][0]["message"].get("content") or ""
                if not content.strip():
                    raise LLMError("模型返回空内容")
                return content.strip()
            except Exception as exc:                      # noqa: BLE001
                last_error = exc
                log.warning("LLM 调用失败(第 %s 次): %s", attempt + 1, exc)
                if attempt < retries:
                    await asyncio.sleep(1.5 * (attempt + 1))
        raise LLMError(str(last_error))

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
