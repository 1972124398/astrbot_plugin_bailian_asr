"""Client for Bailian's duplex WebSocket speech recognition API."""

import asyncio
import json
import re
from dataclasses import dataclass, field
from uuid import uuid4

import aiohttp

DEFAULT_ENDPOINT = "wss://dashscope.aliyuncs.com/api-ws/v1/inference"
DEFAULT_MODEL = "paraformer-realtime-v2"
DEFAULT_TIMEOUT = 150
ENDPOINTS = {
    DEFAULT_ENDPOINT,
    "wss://dashscope-intl.aliyuncs.com/api-ws/v1/inference",
}
WORKSPACE_ENDPOINT = re.compile(
    r"wss://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\."
    r"(?:cn-beijing|ap-southeast-1)\.maas\.aliyuncs\.com/api-ws/v1/inference"
)
FUN_MODEL = re.compile(r"fun-asr(?:-flash-8k|-mtl)?-realtime(?:-\d{4}-\d{2}-\d{2})?")


class BailianError(RuntimeError):
    """Configuration, media or API failure with a diagnostic safe to log."""


@dataclass(frozen=True, slots=True)
class BailianClient:
    api_key: str = field(repr=False)
    endpoint: str = DEFAULT_ENDPOINT
    model: str = DEFAULT_MODEL
    timeout: float = DEFAULT_TIMEOUT
    proxy: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.endpoint not in ENDPOINTS and not WORKSPACE_ENDPOINT.fullmatch(
            self.endpoint
        ):
            raise BailianError("请填写阿里云百炼北京或新加坡的官方 WebSocket 地址。")
        if self.model not in {DEFAULT_MODEL, "paraformer-realtime-8k-v2"} and (
            not FUN_MODEL.fullmatch(self.model)
        ):
            raise BailianError("模型 ID 须为 Paraformer 或 Fun-ASR 的实时识别模型。")
        if self.model.startswith("paraformer-") and (
            "ap-southeast-1" in self.endpoint or "dashscope-intl" in self.endpoint
        ):
            raise BailianError("Paraformer 实时识别使用北京地址及对应 API Key。")
        if not 0 < self.timeout <= 600:
            raise BailianError("超时时间须大于 0 秒且不超过 600 秒。")

    @property
    def sample_rate(self) -> int:
        return 8000 if "-8k-" in self.model else 16000

    async def transcribe(self, pcm: bytes) -> str:
        if self.api_key.startswith("sk-sp-"):
            raise BailianError(
                "Token Plan 套餐 Key 请配置到 aliyun_bailian_token_plan_asr 提供商。"
            )
        if not self.api_key or any(char.isspace() for char in self.api_key):
            raise BailianError("请填写有效的百炼 API Key，或设置 DASHSCOPE_API_KEY。")

        task_id = uuid4().hex
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with asyncio.timeout(self.timeout):
                async with aiohttp.ClientSession() as session:
                    async with session.ws_connect(
                        self.endpoint, headers=headers, proxy=self.proxy
                    ) as socket:
                        return await self._recognize(socket, task_id, pcm)
        except TimeoutError:
            raise BailianError(f"百炼语音识别超时（任务 {task_id}）。") from None
        except aiohttp.WSServerHandshakeError as error:
            hint = (
                "请检查 API Key、业务空间和地域。" if error.status in {401, 403} else ""
            )
            raise BailianError(
                f"百炼 WebSocket 握手失败（HTTP {error.status}，任务 {task_id}）。{hint}"
            ) from None
        except (aiohttp.ClientError, OSError, ValueError):
            raise BailianError(f"百炼 WebSocket 请求失败（任务 {task_id}）。") from None

    async def _recognize(self, socket, task_id: str, pcm: bytes) -> str:
        await socket.send_json(
            _command(
                "run-task",
                task_id,
                {
                    "task_group": "audio",
                    "task": "asr",
                    "function": "recognition",
                    "model": self.model,
                    "parameters": {"format": "pcm", "sample_rate": self.sample_rate},
                    "input": {},
                },
            )
        )
        event, _ = await _receive_event(socket, task_id)
        if event != "task-started":
            raise BailianError(f"百炼返回了非预期的启动事件（任务 {task_id}）。")

        upload = asyncio.create_task(self._send_audio(socket, task_id, pcm))
        download = asyncio.create_task(_collect_text(socket, task_id))
        try:
            _, text = await asyncio.gather(upload, download)
            return text
        finally:
            for task in (upload, download):
                if not task.done():
                    task.cancel()
            await asyncio.gather(upload, download, return_exceptions=True)

    async def _send_audio(self, socket, task_id: str, pcm: bytes) -> None:
        bytes_per_second = self.sample_rate * 2
        chunk_size = bytes_per_second // 10
        for offset in range(0, len(pcm), chunk_size):
            chunk = pcm[offset : offset + chunk_size]
            await socket.send_bytes(chunk)
            await asyncio.sleep(len(chunk) / bytes_per_second)
        await socket.send_json(_command("finish-task", task_id, {"input": {}}))


def _command(action: str, task_id: str, payload: dict) -> dict:
    return {
        "header": {"action": action, "task_id": task_id, "streaming": "duplex"},
        "payload": payload,
    }


async def _receive_event(socket, task_id: str) -> tuple[str, dict]:
    message = await socket.receive()
    if message.type != aiohttp.WSMsgType.TEXT:
        raise BailianError(f"百炼连接在识别完成前结束（任务 {task_id}）。")
    try:
        response = json.loads(message.data)
        header = response["header"]
        if header["task_id"] != task_id or not isinstance(header["event"], str):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise BailianError(f"百炼返回了无效的事件（任务 {task_id}）。") from None

    event = header["event"]
    if event == "task-failed":
        code = header.get("error_code")
        if not isinstance(code, str) or not re.fullmatch(r"[\w.-]{1,80}", code):
            code = "UnknownError"
        raise BailianError(f"百炼语音识别失败（{code}，任务 {task_id}）。")
    return event, response


async def _collect_text(socket, task_id: str) -> str:
    sentences: dict[tuple[str, int], str] = {}
    while True:
        event, response = await _receive_event(socket, task_id)
        if event == "task-finished":
            return " ".join(sentences.values())
        if event != "result-generated":
            continue
        try:
            sentence = response["payload"]["output"]["sentence"]
            if sentence.get("heartbeat") or sentence.get("sentence_end") is not True:
                continue
            text = sentence["text"].strip()
            index = sentence.get("sentence_id", sentence.get("begin_time"))
        except (AttributeError, TypeError, KeyError):
            raise BailianError(
                f"百炼返回了无效的识别结果（任务 {task_id}）。"
            ) from None

        if text:
            key = (
                ("indexed", index)
                if type(index) is int
                else ("sequential", len(sentences))
            )
            sentences[key] = text
