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

    def is_configured(self) -> bool:
        """返回当前是否配置了有效的非占位符 API Key。"""
        return bool(self._api_key) and self._api_key not in PLACEHOLDER_KEYS

    def _validate_config(self) -> None:
        if not self.is_configured():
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


def _is_local_endpoint(url: str) -> bool:
    low = (url or "").strip().lower()
    return any(
        host in low
        for host in ("127.0.0.1", "localhost", "0.0.0.0", "192.168.", "10.", "172.16.")
    )


def build_local_llm_client() -> OpenAICompatibleLLMClient:
    """构建面向内网/本地私有模型的 OpenAI 兼容客户端（不写死特定厂商模型名）。"""
    load_dotenv()
    local_url = (
        os.getenv("LLM_LOCAL_BASE_URL", "").strip()
        or (os.getenv("LLM_BASE_URL", "").strip() if _is_local_endpoint(os.getenv("LLM_BASE_URL", "")) else "")
    )
    if not local_url:
        raise LLMConfigError("尚未配置本地私有模型地址（LLM_LOCAL_BASE_URL）。")
    local_key = os.getenv("LLM_LOCAL_API_KEY", "").strip() or "local-private-key"
    local_model = os.getenv("LLM_LOCAL_MODEL", "").strip() or os.getenv("LLM_MODEL", "").strip() or "local-model"
    return OpenAICompatibleLLMClient(
        api_key=local_key,
        base_url=local_url,
        model=local_model,
    )


def get_report_capabilities() -> dict[str, object]:
    """返回当前后端支持的报告生成模式与可用状态（绝不泄露任何密钥或具体模型品牌名）。"""
    load_dotenv()
    raw_key = os.getenv("LLM_API_KEY", "").strip()
    cloud_available = bool(raw_key) and raw_key not in PLACEHOLDER_KEYS
    local_url = os.getenv("LLM_LOCAL_BASE_URL", "").strip()
    base_url = os.getenv("LLM_BASE_URL", "").strip()
    local_available = bool(local_url) or _is_local_endpoint(base_url)

    default_mode = "cloud_masked" if cloud_available else ("local_llm" if local_available else "offline")
    return {
        "default_mode": default_mode,
        "offline_available": True,
        "cloud_masked_available": cloud_available,
        "local_llm_available": local_available,
        "modes": [
            {
                "key": "offline",
                "label": "纯离线标准模板",
                "available": True,
                "description": "零外网请求，按内部审计准则确定性生成报告",
            },
            {
                "key": "cloud_masked",
                "label": "已脱敏云端辅助",
                "available": cloud_available,
                "description": "外发前自动替换实体名称并剔除原始自由文本摘要",
            },
            {
                "key": "local_llm",
                "label": "本地私有模型",
                "available": local_available,
                "description": "连接内网自部署兼容接口，数据不出内网",
            },
        ],
    }
