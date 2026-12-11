"""功能：以登记候选对单帧做无工具、无记忆的静默判断。
实现：Models 服务处理 provider、凭据和图像协议；本类保留逐次预算与决策校验。
注册参数：root 为工程根；gateway 可注入测试替身，默认连接 ServiceCatalog 的 ModelHub。
"""
import json
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from services.ModelHubGateway import ModelHubGateway


class ScreenModel:
    """从现有主模型链选取视觉模型，严格校验输出结构，失败保持静默。"""

    def __init__(self, root, gateway=None):
        """root 为工程根，gateway 为可选 Models 客户端替身。"""
        self.root, self.gateway = Path(root), gateway
        self.last_errors = []
        self.before_request = None
        self.selected_model = None

    def _hub(self):
        """无参数；惰性构造 ModelHub 客户端。"""
        if self.gateway is None:
            self.gateway = ModelHubGateway(ServiceCatalog(root=self.root).get_service("modelhub"))
        return self.gateway

    def decide_screen(self, raw, context):
        """raw为JPEG字节，context为短期状态；返回是否开口、建议渠道、正文与情绪。"""
        hub = self._hub()
        prompt = (self.root / "prompts/ScreenInitiative.md").read_text("utf-8-sig")
        try:
            result = hub.infer_candidates(prompt, json.dumps(context, ensure_ascii=False), raw,
                                          before_request=self.before_request, validate=self._parse_decision)
            self.selected_model = {key: result[key] for key in ("provider", "model")}
            return result["value"]
        except RuntimeError as error:
            raise RuntimeError("观察模型暂无可用结果") from error
        finally:
            self.last_errors = hub.last_errors

    def _parse_decision(self, value):
        """value 为模型文本；剥离可选 JSON 围栏并验证主动决策结构。"""
        if value.startswith("```json\n") and value.rstrip().endswith("```"):
            value = value.strip()[8:-3].strip()
        return self.validate_decision(json.loads(value))

    def validate_decision(self, value):
        """value为模型JSON；拒绝自由参数、过长正文、伪造情绪或模糊的是否开口字段。"""
        if not isinstance(value, dict) or any(type(value.get(key)) is not bool
                for key in ("speak", "busy", "sensitive")):
            raise ValueError("观察判断字段不完整")
        score = value.get("confidence")
        if type(score) not in (int, float) or not 0 <= score <= 1:
            raise ValueError("观察信心分数无效")
        text, topic = value.get("text"), value.get("topicKey")
        if not isinstance(text, str) or len(text) > 160 or (value["speak"] and not text.strip()):
            raise ValueError("主动正文不合规")
        if not isinstance(topic, str) or not 1 <= len(topic) <= 80:
            raise ValueError("主动主题不合规")
        if value.get("emotion") not in ("neutral", "gentle", "happy", "concerned", "sad", "excited"):
            raise ValueError("主动情绪不合规")
        if value.get("modality") not in ("auto", "text", "tts"):
            raise ValueError("主动渠道不合规")
        return {key: value[key] for key in (
            "speak", "busy", "sensitive", "confidence", "text", "topicKey", "emotion", "modality")}
