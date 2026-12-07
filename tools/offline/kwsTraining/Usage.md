# 唤醒词离线工具

入口：`D:/py39/python.exe -X utf8 tools/offline/kwsTraining/RunTrain.py --help`。
训练、造数与评测必须另开可见的前台 CMD，保留现有进度条与日志。
该工具不注册服务、不被在线终端或服务导入。端侧唤醒词推理另行维护。

原有数据和日志仍在 `runtime/kwsTraining`；原有权重默认位置不变。
`SYNLOVE_KWS_DATA`、`SYNLOVE_KWS_MODEL`、`SYNLOVE_KWS_TTS_DIR` 继续覆盖对应目录。
负样本文案随源码移动。迁移不触碰实际训练资产，本轮没有运行训练或语音合成。
重训练时再安装 numpy、torch、sherpa-onnx 等训练依赖；查看帮助不加载这些模型依赖。
