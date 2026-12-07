"""配置加载器：读 newsDigest/config/newsDigest.json，补默认值并解析成绝对路径。

职责：
- 把 JSON 配置读成 dict，缺字段用默认值补齐（避免改配置时漏项就崩）；
- 浏览器渲染交crawler公共MCP，不在新闻源码目录启动浏览器或保存临时资料；
- 校验关注画像，目标账号和平台投递策略由通道服务管理。

注册参数（全部可选，默认值见 DEFAULT）：
    interest：关注画像文字，默认"AI/科技、消费、民生、健康"
    maxItems：一条消息最多写几条新闻，默认 3
    maxChars：消息字数上限，默认 120
"""

import json
import os
import tempfile
from pathlib import Path
from kernel.registry.ServiceCatalog import ServiceCatalog

DEFAULT = {
    "enabled": True,
    "sources": [],
    "interest": "关心 AI 与科技新品、消费与价格、健康和居家安全、本地民生政策；不关心体育赛事、娱乐八卦、明星绯闻。",
    "maxItems": 3,
    "maxChars": 120,
    "gemma": {
        "endpoint": "http://127.0.0.1:8080/v1/chat/completions",
        "model": "gemma-4-E4B-it-Q4_K_M",
        "timeoutSeconds": 240,
    },
    "push": {"channel": "qq", "userOpenid": "", "allowWakeupFallback": True},
    "browser": {
        "timeoutSeconds": 120,
    },
}


class NewsConfig:
    """读取并规范化采集/筛选/推送配置。"""

    def __init__(self, project_root, config_path=None):
        """project_root：项目根目录（用来解析相对路径）；config_path：配置文件，默认 config/newsDigest.json。"""
        self.root = Path(project_root)
        self.path = Path(config_path or os.environ.get("SYNLOVE_DIGEST_CONFIG") or
                         self.root / "newsDigest" / "config" / "newsDigest.json")

    def read_config(self):
        """无参数；读取原配置对象，失败时保留原文件。"""
        config = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if not isinstance(config, dict):
            raise ValueError("新闻配置必须为对象")
        return config

    def write_config(self, config):
        """config 为完整配置；同目录原子替换，失败时保留原文件。"""
        name = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                             prefix=".digest-", suffix=".tmp", delete=False) as handle:
                name = handle.name
                json.dump(config, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(name, self.path)
        finally:
            if name:
                Path(name).unlink(missing_ok=True)

    def load(self):
        """读配置并与默认值做浅合并-深合并，返回规范化后的 dict。"""
        raw = self.read_config()
        registry = ServiceCatalog()
        service = registry.get_service("llm")
        rsshub = registry.get_service("rsshub")
        merged = json.loads(json.dumps(DEFAULT))
        for key, value in raw.items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key].update(value)
            else:
                merged[key] = value
        merged["rsshubBase"] = rsshub["baseURL"]
        # 统一服务注册表拥有地址和模型；新闻配置保留业务生成参数。
        merged["gemma"].update({
            "endpoint": service["baseURL"] + "/chat/completions",
            "model": service["model"],
            "timeoutSeconds": service["timeoutSeconds"],
            "apiKeyEnv": service.get("apiKeyEnv", ""),
        })
        if not merged["interest"].strip():
            raise ValueError("interest 不能为空：没有关注画像就没法筛选")
        return merged
