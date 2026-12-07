# Alibaba Cloud Bailian ASR for AstrBot

[简体中文](README.md) · [Changelog](CHANGELOG.md) · [0BSD license](LICENSE)

This plugin registers a native speech-to-text provider for AstrBot. Alibaba Cloud Model Studio transcribes voice messages and AstrBot passes the text through its regular message pipeline.

For **Token Plan**, add `aliyun_bailian_token_plan_asr` in AstrBot and use `qwen-audio-3.0-asr-flash` with your subscription key. You can leave the key field empty if `BAILIAN_TOKEN_PLAN_API_KEY` is set. The provider defaults to the Beijing endpoint. For a Singapore subscription, replace the endpoint host with `token-plan.ap-southeast-1.maas.aliyuncs.com`. [Token Plan ASR API](https://help.aliyun.com/en/model-studio/token-plan-speech-recognition)

1. In the AstrBot dashboard, install the plugin from `https://github.com/1972124398/astrbot_plugin_bailian_asr`.
2. Under **Providers → Speech to Text**, add `aliyun_bailian_asr`, supply a Bailian API key, save, and enable it. The default endpoint and `paraformer-realtime-v2` model use the Beijing region. You can leave the key field empty and set `DASHSCOPE_API_KEY` in the AstrBot process environment.
3. Under **Config Files → AI → Models**, enable **Speech Recognition**, select your new default speech-to-text model and save. Test the model from the Providers page and then send a voice message to the bot.

Requires AstrBot 4.29.4 or newer in the 4.x series. Install FFmpeg in AstrBot's runtime environment for platform formats such as SILK, AMR, and Opus and WAV files that need resampling. The plugin accepts up to 120 seconds and 32 MiB per audio file. Audio sent through this provider goes to Alibaba Cloud Model Studio and may incur API usage charges.

For a dedicated Beijing workspace, use `wss://<WorkspaceId>.cn-beijing.maas.aliyuncs.com/api-ws/v1/inference`. For a Singapore workspace, use `wss://<WorkspaceId>.ap-southeast-1.maas.aliyuncs.com/api-ws/v1/inference` with an available Fun-ASR Realtime model. Replace `<WorkspaceId>` with the actual ID. The Chinese README includes the settings and troubleshooting guide. [Paraformer documentation](https://help.aliyun.com/en/model-studio/websocket-for-paraformer-real-time-service) · [Fun-ASR documentation](https://help.aliyun.com/en/model-studio/fun-asr-realtime-websocket-api)

Contributions via issues and pull requests are welcome. To run the tests without cloud credentials, install the Python dependencies in `requirements.txt` and AstrBot, then run `python -m unittest discover -s tests -t .. -v` from the repository. FFmpeg enables the audio conversion test.
