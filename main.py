"""Expose Bailian as a native AstrBot speech-to-text provider."""

import os
from pathlib import Path

from astrbot.api import logger
from astrbot.api.provider import ProviderType, STTProvider
from astrbot.api.star import Star
from astrbot.core.provider.register import (
    provider_cls_map,
    provider_registry,
    register_provider_adapter,
)
from astrbot.core.utils.astrbot_path import get_astrbot_path

from . import token_plan
from .audio import load_pcm
from .bailian import (
    DEFAULT_ENDPOINT,
    DEFAULT_MODEL,
    DEFAULT_TIMEOUT,
    BailianClient,
    BailianError,
)

ADAPTER_TYPE = "aliyun_bailian_asr"
TOKEN_PLAN_TYPE = "aliyun_bailian_token_plan_asr"
PROVIDER_TEMPLATE = {
    "id": "bailian_asr",
    "provider": "dashscope",
    "type": ADAPTER_TYPE,
    "provider_type": "speech_to_text",
    "enable": False,
    "api_key": "",
    "api_base": DEFAULT_ENDPOINT,
    "model": DEFAULT_MODEL,
    "timeout": DEFAULT_TIMEOUT,
    "proxy": "",
}


def request_timeout(config: dict) -> float:
    try:
        return float(config.get("timeout") or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        raise BailianError("超时时间须填写秒数。") from None


class BailianSTTProvider(STTProvider):
    default_model = DEFAULT_MODEL

    def __init__(self, provider_config: dict, provider_settings: dict) -> None:
        super().__init__(provider_config, provider_settings)
        self.set_model(str(provider_config.get("model") or self.default_model).strip())

    def _client(self) -> BailianClient | token_plan.TokenPlanClient:
        config = self.provider_config
        return BailianClient(
            api_key=str(config.get("api_key") or "").strip()
            or os.getenv("DASHSCOPE_API_KEY", "").strip(),
            endpoint=str(config.get("api_base") or DEFAULT_ENDPOINT).strip(),
            model=self.get_model(),
            timeout=request_timeout(config),
            proxy=str(config.get("proxy") or "").strip() or None,
        )

    async def get_text(self, audio_url: str) -> str:
        client = self._client()
        pcm = await load_pcm(Path(audio_url), client.sample_rate)
        return await client.transcribe(pcm)

    async def test(self) -> None:
        sample = Path(get_astrbot_path()) / "samples" / "stt_health_check.wav"
        if sample.is_file():
            await self.get_text(str(sample))
            return
        # AstrBot wheels can omit the sample. Probe the full ASR handshake with
        # one second of valid silence so the dashboard still checks connectivity.
        client = self._client()
        await client.transcribe(bytes(client.sample_rate * 2))


class TokenPlanSTTProvider(BailianSTTProvider):
    default_model = token_plan.MODEL

    def _client(self) -> token_plan.TokenPlanClient:
        if self.get_model() != token_plan.MODEL:
            raise BailianError(f"Token Plan 语音识别请使用 {token_plan.MODEL}。")
        config = self.provider_config
        return token_plan.TokenPlanClient(
            api_key=str(config.get("api_key") or "").strip()
            or os.getenv("BAILIAN_TOKEN_PLAN_API_KEY", "").strip(),
            endpoint=str(config.get("api_base") or token_plan.DEFAULT_ENDPOINT).strip(),
            timeout=request_timeout(config),
            proxy=str(config.get("proxy") or "").strip() or None,
        )


ADAPTERS = {
    ADAPTER_TYPE: (BailianSTTProvider, "阿里云百炼 ASR", PROVIDER_TEMPLATE),
    TOKEN_PLAN_TYPE: (
        TokenPlanSTTProvider,
        "阿里云百炼 Token Plan ASR",
        {
            **PROVIDER_TEMPLATE,
            "type": TOKEN_PLAN_TYPE,
            "id": "bailian_token_plan_asr",
            "model": token_plan.MODEL,
            "api_base": token_plan.DEFAULT_ENDPOINT,
        },
    ),
}


class BailianASRPlugin(Star):
    async def initialize(self) -> None:
        manager = self.context.provider_manager
        async with manager.reload_lock:
            for name, (provider, display, template) in ADAPTERS.items():
                register_provider_adapter(
                    name,
                    display,
                    provider_type=ProviderType.SPEECH_TO_TEXT,
                    default_config_tmpl=template.copy(),
                    provider_display_name=display,
                )(provider)

            # AstrBot loads providers after plugins on cold start. This task is
            # assigned at the end of the manager's initialization, including
            # when no other provider is configured.
            if getattr(manager, "_mcp_init_task", None) is None:
                return
            for config in manager.providers_config:
                merged = manager.get_merged_provider_config(config)
                if (
                    merged.get("type") not in ADAPTERS
                    or not merged.get("enable")
                    or merged["id"] in manager.inst_map
                ):
                    continue
                try:
                    await manager.load_provider(config)
                except Exception as error:
                    logger.warning(
                        "百炼 ASR 提供商 %s 加载失败：%s", merged["id"], error
                    )

    async def terminate(self) -> None:
        manager = self.context.provider_manager
        async with manager.reload_lock:
            for provider_id, instance in list(manager.inst_map.items()):
                if isinstance(instance, BailianSTTProvider):
                    await manager.terminate_provider(provider_id)
            for name, (provider, _, _) in ADAPTERS.items():
                metadata = provider_cls_map.get(name)
                if metadata is not None and metadata.cls_type is provider:
                    del provider_cls_map[name]
                    provider_registry.remove(metadata)
            if manager.curr_stt_provider_inst is None and manager.stt_provider_insts:
                manager.curr_stt_provider_inst = manager.stt_provider_insts[0]
