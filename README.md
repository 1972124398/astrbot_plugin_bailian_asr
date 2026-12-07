# AstrBot 阿里云百炼 ASR

[English](README.en.md) · [更新记录](CHANGELOG.md) · [0BSD 许可证](LICENSE)

为 AstrBot 添加原生语音转文字提供商。语音消息经阿里云百炼转写后，文本进入 AstrBot 的正常消息流程，可搭配任意已配置的对话模型。

## 安装与启用

需要 AstrBot `4.29.4` 或更新的 4.x 版本。对于 SILK、AMR、OGG/Opus、MP3、M4A 或需要重新采样的 WAV，请在 **AstrBot 运行所在环境**安装 FFmpeg，并确保其可从 `PATH` 调用。Docker 用户需检查容器内部。符合模型采样率的单声道 16 位 PCM WAV 可直接发送。

1. 打开 AstrBot WebUI 的 **插件 → 安装插件**，粘贴下面的仓库地址并安装。

   ```text
   https://github.com/1972124398/astrbot_plugin_bailian_asr
   ```

2. 打开 **模型提供商 → 语音转文字 → 新增**，选择 `aliyun_bailian_asr`。填写百炼 API Key，保存并启用。使用北京地域时可先保留默认地址和 `paraformer-realtime-v2`。
3. 打开对应的 **配置文件 → AI → 模型**，启用 **语音识别**，将 **默认语音转文本模型**设为刚添加的提供商并保存。
4. 在模型提供商页面运行一次测试，再在机器人所在的聊天里发送一条语音消息。如果会话已覆盖默认提供商，可用管理员命令 `/provider stt <序号>` 切换。

也可将仓库克隆到 `data/plugins/astrbot_plugin_bailian_asr` 并重启 AstrBot，或从 GitHub Release 下载 ZIP 后通过 WebUI 上传。[AstrBot 插件安装文档](https://docs.astrbot.app/use/plugin.html) · [百炼 API Key](https://help.aliyun.com/zh/model-studio/get-api-key)

## 配置

### Token Plan 套餐

在 **模型提供商 → 语音转文字 → 新增** 选择 `aliyun_bailian_token_plan_asr`，API Key 填 `sk-sp-` 开头的套餐 Key，也可留空并在 AstrBot 进程设置 `BAILIAN_TOKEN_PLAN_API_KEY`。模型使用 `qwen-audio-3.0-asr-flash`。把新增提供商选为配置文件的默认语音转文本模型。

API Base URL 默认 `https://token-plan.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation`。新加坡套餐把域名改为 `token-plan.ap-southeast-1.maas.aliyuncs.com`。插件将本地语音转为 WAV，通过 HTTPS 一次提交并返回最终文本，每条最多 120 秒。[Token Plan ASR 文档](https://help.aliyun.com/zh/model-studio/token-plan-speech-recognition) · [配套 TTS 插件](https://github.com/1972124398/astrbot_plugin_bailian_tts)

### 百炼按量调用

| WebUI 字段 | 说明 |
| --- | --- |
| API Key | 对应地域和业务空间的百炼 Key。留空时读取 AstrBot 进程的 `DASHSCOPE_API_KEY`。 |
| API Base URL | 默认为 `wss://dashscope.aliyuncs.com/api-ws/v1/inference`。业务空间专属地址见下表。 |
| 模型 ID | 默认为 `paraformer-realtime-v2`。北京也可填写 `fun-asr-realtime` 或对应的可用版本。 |
| 超时时间 | 默认 150 秒，覆盖 WebSocket 连接、按音频时长上传及等待转写结果。 |
| 代理 | 可选 HTTP(S) 代理。 |

| 百炼地域 | 业务空间 WebSocket 地址 | 模型 |
| --- | --- | --- |
| 华北 2（北京） | `wss://<WorkspaceId>.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference` | Paraformer、Fun-ASR |
| 新加坡 | `wss://<WorkspaceId>.ap-southeast-1.maas.aliyuncs.com/api-ws/v1/inference` | 业务空间已开通的 Fun-ASR 实时模型 |

把 `<WorkspaceId>` 替换为实际业务空间 ID。插件按模型发送 16 kHz 或 8 kHz 单声道 PCM，返回完整的最终转写。单条语音上限为 120 秒，输入文件上限为 32 MiB。百炼端模型可用性和用量计费以对应账号与地域为准。[Paraformer WebSocket 文档](https://help.aliyun.com/zh/model-studio/websocket-for-paraformer-real-time-service) · [Fun-ASR WebSocket 文档](https://help.aliyun.com/zh/model-studio/fun-asr-realtime-websocket-api)

## 数据与排查

- 启用后，AstrBot 交给该提供商的语音音频会通过 WebSocket 发给所选地域的阿里云百炼，可产生 API 用量。插件日志保留错误码和任务 ID。使用 WebUI 填写的密钥由 AstrBot 的提供商配置管理。
- 新增列表里找不到提供商时，确认插件已启动，再刷新 WebUI。看到 HTTP 401 或 403 时，检查 API Key 的地域、业务空间和授权。AstrBot 缺少内置测试音频时，「测试模型」会用一秒静音探测连接，实际转写效果可用聊天语音验证。
- WAV 可用但聊天语音失败时，优先检查 AstrBot 运行环境中的 FFmpeg。SILK 还需要 AstrBot 自带的 `silk-python` 依赖。向公开 Issue 提交信息前，请移除 API Key、聊天音频和识别文本。

## 开发

完整插件源码、测试和 CI 配置随仓库发布。使用 Python 3.12+ 与 AstrBot 4.x。在仓库目录运行以下命令。测试通过本地 WebSocket 模拟百炼，覆盖 AstrBot 的注册和重载以及音频转写，无需云端凭据。安装 FFmpeg 后也会运行音频转换测试。

```sh
python -m pip install -r requirements.txt "AstrBot==4.30.3"
python -m unittest discover -s tests -t .. -v
```

欢迎通过 GitHub 提交 Issue 和 Pull Request。修改可直接按 [0BSD](LICENSE) 授权，无需签署 CLA。
