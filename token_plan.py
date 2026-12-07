"""Token Plan's synchronous Qwen-Audio transcription API."""

import base64
import io
import wave
from dataclasses import dataclass, field

import aiohttp

from .bailian import BailianError

MODEL = "qwen-audio-3.0-asr-flash"
PATH = "/api/v1/services/aigc/multimodal-generation/generation"
DEFAULT_ENDPOINT = "https://token-plan.cn-beijing.maas.aliyuncs.com" + PATH
ENDPOINTS = {
    DEFAULT_ENDPOINT,
    "https://token-plan.ap-southeast-1.maas.aliyuncs.com" + PATH,
}


@dataclass(frozen=True, slots=True)
class TokenPlanClient:
    api_key: str = field(repr=False)
    endpoint: str
    timeout: float
    proxy: str | None = field(repr=False)
    sample_rate = 16000

    def __post_init__(self) -> None:
        if self.endpoint not in ENDPOINTS:
            raise BailianError("请选择北京或新加坡的官方 Token Plan 语音识别地址。")
        if not self.api_key.startswith("sk-sp-") or any(
            c.isspace() for c in self.api_key
        ):
            raise BailianError(
                "请填写 Token Plan 套餐 Key，或设置 BAILIAN_TOKEN_PLAN_API_KEY。"
            )
        if not 0 < self.timeout <= 600:
            raise BailianError("超时时间须大于 0 秒且不超过 600 秒。")

    async def transcribe(self, pcm: bytes) -> str:
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(self.sample_rate)
            wav.writeframes(pcm)
        encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
        payload = {
            "model": MODEL,
            "input": {
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "input_audio",
                                "input_audio": {
                                    "data": f"data:audio/wav;base64,{encoded}"
                                },
                            }
                        ],
                    }
                ]
            },
            "parameters": {"format": "wav", "sample_rate": self.sample_rate},
        }
        try:
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout)
            ) as session:
                async with session.post(
                    self.endpoint,
                    json=payload,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    proxy=self.proxy,
                    allow_redirects=False,
                ) as response:
                    if response.status != 200:
                        raise BailianError(
                            f"Token Plan 语音识别失败（HTTP {response.status}）。请检查套餐权限、Key 和地域。"
                        )
                    result = await response.json(content_type=None)
        except TimeoutError:
            raise BailianError("Token Plan 语音识别超时。") from None
        except (aiohttp.ClientError, ValueError):
            raise BailianError("Token Plan 语音识别请求失败或响应无效。") from None

        try:
            text = result["output"]["text"]
            if not isinstance(text, str):
                raise TypeError
        except (TypeError, KeyError):
            raise BailianError("Token Plan 语音识别响应缺少转写文本。") from None
        return text.strip()
