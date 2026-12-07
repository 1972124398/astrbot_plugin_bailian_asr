import asyncio
import base64
import io
import os
import shutil
import struct
import subprocess
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer
from astrbot.core.provider.manager import ProviderManager
from astrbot.core.provider.register import provider_cls_map, provider_registry
from astrbot.dashboard.services.config_service import ProviderConfigService

from astrbot_plugin_bailian_asr import bailian, token_plan
from astrbot_plugin_bailian_asr.audio import load_pcm
from astrbot_plugin_bailian_asr.main import (
    ADAPTER_TYPE,
    ADAPTERS,
    PROVIDER_TEMPLATE,
    TOKEN_PLAN_TYPE,
    BailianASRPlugin,
)


def write_wav(path: Path, pcm: bytes, rate: int = 16000, channels: int = 1):
    with wave.open(str(path), "wb") as wav:
        wav.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        wav.writeframes(pcm)


class PluginIntegrationTest(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.provider_config = {**PROVIDER_TEMPLATE, "enable": True}
        config = {
            "provider": [self.provider_config],
            "provider_settings": {},
            "provider_stt_settings": {"provider_id": self.provider_config["id"]},
        }
        manager = ProviderManager(
            SimpleNamespace(confs={"default": config}),
            None,
            SimpleNamespace(default_persona=None),
        )
        self.manager = manager
        self.dashboard = ProviderConfigService(
            SimpleNamespace(astrbot_config=config, provider_manager=manager)
        )
        self.plugin = BailianASRPlugin(SimpleNamespace(provider_manager=manager))
        self.addAsyncCleanup(self.plugin.terminate)

    async def test_dashboard_registration_cold_start_and_reload(self):
        await self.plugin.initialize()
        self.assertEqual(self.manager.stt_provider_insts, [])
        templates = self.dashboard.get_provider_schema()["config_schema"]["provider"][
            "config_template"
        ]
        self.assertEqual(templates[ADAPTER_TYPE]["provider_type"], "speech_to_text")
        self.assertEqual(templates[TOKEN_PLAN_TYPE]["model"], token_plan.MODEL)

        await self.manager.load_provider(self.provider_config)
        instance = self.manager.inst_map[self.provider_config["id"]]
        self.assertIs(self.manager.curr_stt_provider_inst, instance)
        self.assertEqual(instance.meta().model, bailian.DEFAULT_MODEL)

        await self.plugin.terminate()
        self.assertNotIn(ADAPTER_TYPE, provider_cls_map)
        self.assertNotIn(TOKEN_PLAN_TYPE, provider_cls_map)
        self.assertEqual(self.manager.inst_map, {})
        self.assertEqual(self.manager.stt_provider_insts, [])
        self.manager._mcp_init_task = object()
        await self.plugin.initialize()
        self.assertEqual(len(self.manager.stt_provider_insts), 1)
        self.assertEqual(sum(p.type == ADAPTER_TYPE for p in provider_registry), 1)

    async def test_token_plan_provider_posts_wav_and_returns_transcript(self):
        received = []

        async def recognize(request):
            received.append(
                (request.headers.get("Authorization"), await request.json())
            )
            return web.json_response({"output": {"text": " 测试成功。 "}})

        app = web.Application()
        app.router.add_post("/", recognize)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        endpoint = str(server.make_url("/"))
        config = {**ADAPTERS[TOKEN_PLAN_TYPE][2], "enable": True, "api_base": endpoint}
        await self.plugin.initialize()
        await self.manager.load_provider(config)
        provider = self.manager.inst_map[config["id"]]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.wav"
            pcm = struct.pack("<h", 300) * 500
            write_wav(path, pcm)
            with (
                patch.object(token_plan, "ENDPOINTS", {endpoint}),
                patch.dict(os.environ, {"BAILIAN_TOKEN_PLAN_API_KEY": "sk-sp-test"}),
            ):
                self.assertEqual(await provider.get_text(str(path)), "测试成功。")
        [(auth, payload)] = received
        self.assertEqual(auth, "Bearer sk-sp-test")
        self.assertEqual(payload["model"], token_plan.MODEL)
        self.assertEqual(payload["parameters"], {"format": "wav", "sample_rate": 16000})
        content = payload["input"]["messages"][0]["content"][0]
        self.assertEqual(content["type"], "input_audio")
        with wave.open(
            io.BytesIO(
                base64.b64decode(content["input_audio"]["data"].split(",", 1)[1])
            ),
            "rb",
        ) as wav:
            self.assertEqual(wav.readframes(wav.getnframes()), pcm)

    async def test_native_provider_with_websocket(self):
        pcm = struct.pack("<h", 100) * 480
        received = bytearray()
        commands = []
        authorization = []

        async def serve(request):
            authorization.append(request.headers.get("Authorization"))
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            start = await socket.receive_json()
            commands.append(start)
            task_id = start["header"]["task_id"]

            async def send(event, sentence=None):
                await socket.send_json(
                    {
                        "header": {"task_id": task_id, "event": event},
                        "payload": {"output": {"sentence": sentence}},
                    }
                )

            await send("task-started")
            async for message in socket:
                if message.type == WSMsgType.BINARY:
                    received.extend(message.data)
                    await send(
                        "result-generated", {"sentence_end": False, "text": "中间"}
                    )
                if message.type == WSMsgType.TEXT:
                    commands.append(message.json())
                    break
            for sentence in (
                {
                    "sentence_id": 0,
                    "sentence_end": True,
                    "heartbeat": True,
                    "text": "心跳",
                },
                {"sentence_id": 1, "sentence_end": True, "text": "第一句。"},
                {"sentence_id": 1, "sentence_end": True, "text": "第一句。"},
                {"sentence_id": 2, "sentence_end": True, "text": "Second sentence."},
            ):
                await send("result-generated", sentence)
            await send("task-finished")
            await socket.close()
            return socket

        server = await self.start_server(serve)
        endpoint = str(server.make_url("/").with_scheme("ws"))
        self.provider_config.update(api_base=endpoint, model="fun-asr-realtime")
        await self.plugin.initialize()
        await self.manager.load_provider(self.provider_config)
        provider = self.manager.inst_map[self.provider_config["id"]]

        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.wav"
            write_wav(path, pcm)
            with (
                patch.object(bailian, "ENDPOINTS", {endpoint}),
                patch.dict(os.environ, {"DASHSCOPE_API_KEY": "test-only"}),
            ):
                self.assertEqual(
                    await provider.get_text(str(path)), "第一句。 Second sentence."
                )
            self.assertTrue(path.is_file())

        self.assertEqual(authorization, ["Bearer test-only"])
        self.assertEqual(received, pcm)
        start, finish = commands
        self.assertEqual(start["header"]["action"], "run-task")
        self.assertEqual(start["payload"]["model"], "fun-asr-realtime")
        self.assertEqual(
            start["payload"]["parameters"], {"format": "pcm", "sample_rate": 16000}
        )
        self.assertEqual(finish["header"]["task_id"], start["header"]["task_id"])
        self.assertEqual(finish["header"]["action"], "finish-task")
        self.assertEqual(finish["payload"], {"input": {}})

    async def test_dashboard_check_without_bundled_sample(self):
        self.provider_config.update(
            api_key="test-only", model="paraformer-realtime-8k-v2"
        )
        await self.plugin.initialize()
        await self.manager.load_provider(self.provider_config)
        with (
            TemporaryDirectory() as directory,
            patch(
                "astrbot_plugin_bailian_asr.main.get_astrbot_path",
                return_value=directory,
            ),
            patch.object(
                bailian.BailianClient, "transcribe", new_callable=AsyncMock
            ) as send,
        ):
            result = await self.dashboard.test_provider(self.provider_config["id"])
        self.assertEqual(result["status"], "available")
        send.assert_awaited_once_with(bytes(8000 * 2))

    async def test_remote_failure_and_timeout(self):
        async def reject(request):
            return web.Response(status=401, text="auth diagnostic: test-only")

        async def stall(request):
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            async for _ in socket:
                pass
            return socket

        async def fail_task(request):
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            command = await socket.receive_json()
            await socket.send_json(
                {
                    "header": {
                        "task_id": command["header"]["task_id"],
                        "event": "task-failed",
                        "error_code": "InvalidParameter",
                        "error_message": "test-only",
                    }
                }
            )
            await socket.close()
            return socket

        for handler, message in (
            (reject, "HTTP 401"),
            (stall, "超时"),
            (fail_task, "InvalidParameter"),
        ):
            with self.subTest(handler=handler.__name__):
                server = await self.start_server(handler)
                endpoint = str(server.make_url("/").with_scheme("ws"))
                with patch.object(bailian, "ENDPOINTS", {endpoint}):
                    client = bailian.BailianClient("test-only", endpoint, timeout=0.2)
                    with self.assertRaisesRegex(bailian.BailianError, message) as error:
                        await client.transcribe(b"\x00\x00")
                self.assertNotIn("test-only", str(error.exception))
                self.assertNotIn("test-only", repr(client))

    async def start_server(self, handler):
        app = web.Application()
        app.router.add_get("/", handler)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        return server


class AudioTest(IsolatedAsyncioTestCase):
    async def test_missing_truncated_and_overlong_audio(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.wav"
            with self.assertRaises(FileNotFoundError):
                await load_pcm(path, 16000)
            write_wav(path, b"\0\0" * 10)
            path.write_bytes(path.read_bytes()[:-2])
            with self.assertRaisesRegex(bailian.BailianError, "不完整"):
                await load_pcm(path, 16000)
            write_wav(path, b"\0\0" * (16000 * 120 + 1))
            with self.assertRaisesRegex(bailian.BailianError, "120 秒"):
                await load_pcm(path, 16000)

    @skipUnless(shutil.which("ffmpeg"), "FFmpeg unavailable")
    async def test_ffmpeg_converts_stereo_opus_to_mono_8k(self):
        with TemporaryDirectory() as directory:
            wav = Path(directory) / "stereo.wav"
            opus = Path(directory) / "voice.ogg"
            write_wav(wav, struct.pack("<hh", 200, 200) * 1600, channels=2)
            await asyncio.to_thread(
                subprocess.run,
                ["ffmpeg", "-v", "error", "-i", str(wav), "-c:a", "libopus", str(opus)],
                check=True,
            )
            pcm = await load_pcm(opus, 8000)
            self.assertEqual(len(pcm), 1600)
            self.assertNotEqual(pcm, bytes(len(pcm)))


class ConfigTest(IsolatedAsyncioTestCase):
    async def test_region_and_endpoint_validation(self):
        singapore = (
            "wss://llm-example.ap-southeast-1.maas.aliyuncs.com/api-ws/v1/inference"
        )
        with self.assertRaisesRegex(bailian.BailianError, "北京"):
            bailian.BailianClient("test-only", singapore)
        self.assertEqual(
            bailian.BailianClient("", singapore, "fun-asr-realtime").sample_rate, 16000
        )
        self.assertEqual(
            bailian.BailianClient("", model="paraformer-realtime-8k-v2").sample_rate,
            8000,
        )
        with self.assertRaisesRegex(bailian.BailianError, "官方"):
            bailian.BailianClient(
                "test-only",
                "wss://dashscope.aliyuncs.com.example.net/api-ws/v1/inference",
            )
        with self.assertRaisesRegex(bailian.BailianError, "API Key"):
            await bailian.BailianClient("").transcribe(b"\x00\x00")
