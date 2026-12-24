"""大模型客户端抽象层（v0.4）：Protocol 接口 + OpenAI 兼容实现。

安全与工程设计：
1. API Key 仅从环境变量 / 本地 `.env` 读取，严禁硬编码到代码中。
2. 通过 `typing.Protocol` 解耦业务编排层与具体厂商 SDK，测试可直接注入 FakeLLMClient。
3. 底层异常统一包装为 LLMConfigError / LLMServiceError，避免泄露敏感配置或原始堆栈。
"""

from __future__ import annotations

import os
from typing import Protocol

from dotenv import load_dotenv
from openai import OpenAI

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"
PLACEHOLDER_KEYS = {"", "your_api_key_here", "REPLACE_ME", "sk-your-key"}


class LLMConfigError(Exception):
    """未配置 API Key 或模型配置缺失/无效。"""


class LLMServiceError(Exception):
    """上游大模型接口调用失败、网络异常或超时。"""


class LLMClient(Protocol):
    """大模型客户端最小抽象接口。"""

    @property
    def model_name(self) -> str: ...

    def generate_report(self, system_prompt: str, user_prompt: str) -> str: ...


class OpenAICompatibleLLMClient:
    """兼容 OpenAI Chat Completions 协议的客户端（默认适配 DeepSeek）。"""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 30.0,
        temperature: float = 0.1,
    ) -> None:
        load_dotenv()
        self._api_key = (api_key if api_key is not None else os.getenv("LLM_API_KEY", "")).strip()
        self._base_url = (
            base_url if base_url is not None else os.getenv("LLM_BASE_URL", DEFAULT_BASE_URL)
        ).strip() or DEFAULT_BASE_URL
        self._model = (
            model if model is not None else os.getenv("LLM_MODEL", DEFAULT_MODEL)
        ).strip() or DEFAULT_MODEL
        self._timeout = timeout
        self._temperature = temperature

    @property
    def model_name(self) -> str:
        return self._model

    def _validate_config(self) -> None:
        if not self._api_key or self._api_key in PLACEHOLDER_KEYS:
            raise LLMConfigError(
                "尚未配置有效的 LLM_API_KEY。请在项目根目录复制 .env.example 为 .env 并填入真实 API Key。"
            )

    def generate_report(self, system_prompt: str, user_prompt: str) -> str:
        """调用上游大模型生成风险简报 Markdown。"""
        self._validate_config()
        try:
            client = OpenAI(
                api_key=self._api_key,
                base_url=self._base_url,
                timeout=self._timeout,
            )
            response = client.chat.completions.create(
                model=self._model,
                temperature=self._temperature,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            )
            content = response.choices[0].message.content
            if not content or not content.strip():
                raise LLMServiceError("上游大模型返回了空内容")
            return content.strip()
        except (LLMConfigError, LLMServiceError):
            raise
        except Exception as exc:
            raise LLMServiceError("调用大模型服务失败或超时，请稍后重试") from exc
