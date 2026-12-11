"""功能：为在场推断提交无工具、无记忆的单轮文本判定。
实现：候选顺序与推理由 Models 服务提供；本类只管理调用方冷却和提示词。
注册参数：root 为工程根；gateway 可注入测试替身，默认按 ServiceCatalog 连接 ModelHub。
"""
import json
from pathlib import Path

from kernel.registry.ServiceCatalog import ServiceCatalog
from services.ModelHubGateway import ModelHubGateway


class PresenceModelClient:
    """在场推断的模型调用者，不读取 provider 凭据与地址。"""

    def __init__(self, root, gateway=None):
        """root 为工程根；gateway 为可选 Models 客户端替身。"""
        self.root = Path(root)
        self.gateway = gateway
        self.last_errors = []

    def _hub(self):
        """无参数；惰性构造 ModelHub 客户端，避免初始化时访问运行配置。"""
        if self.gateway is None:
            self.gateway = ModelHubGateway(ServiceCatalog(root=self.root).get_service("modelhub"))
        return self.gateway

    def ask(self, context):
        """context 为在场证据；按 Models 登记顺序逐一请求，返回第一份有效文本。"""
        hub = self._hub()
        prompt = (self.root / "prompts/PresenceReasoning.md").read_text("utf-8-sig")
        text = json.dumps(context, ensure_ascii=False)
        try:
            return hub.infer_candidates(prompt, text)["value"]
        except RuntimeError as error:
            raise RuntimeError("在场判定模型暂无可用结果") from error
        finally:
            self.last_errors = hub.last_errors
