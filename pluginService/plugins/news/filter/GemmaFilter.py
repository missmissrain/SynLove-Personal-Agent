"""Gemma 筛选与改写：把新闻标题列表交给本机 llama-server，返回一条可推送的短消息。

职责：
- 用**硬约束提示词**（必须写主体/地点/数字、禁止空泛评价、限字数）让 7.5B 的 Gemma 也能稳定产出；
- 调用 ModelHub 的唯一模型客户端，失败重试一次；
- 输出超字数时按句号截断（不硬切半句），并打印提示便于调参。

注册参数：root 为服务根目录；模型地址和模型名由 ModelHub 登记。
"""

import time
from pathlib import Path


class GemmaFilter:
    """用本机 Gemma 做"挑几条 + 改写成一条消息"。"""

    def __init__(self, root=None):
        """root 为插件项目根；从 ServiceCatalog 创建唯一模型客户端。"""
        from kernel.registry.ServiceCatalog import ServiceCatalog
        from services.ModelHub import ModelHub
        registry = ServiceCatalog(root=root) if root is not None else ServiceCatalog()
        self.client = ModelHub(registry).client("llm")
        self.model = self.client.config["model"]

    def build_prompt(self, items, interest, max_items, max_chars):
        """拼提示词：关注画像 + 标题清单 + 硬约束 + 一个范例（防止退化成"分点复述标题"）。"""
        titles = "\n".join(f"- [{item.get('time', '')}] {item['title']}" for item in items)
        path = Path(__file__).resolve().parents[1] / "prompts" / "NewsSummary.md"
        return path.read_text(encoding="utf-8").rstrip().format(
            interest=interest, titles=titles, max_items=max_items, max_chars=max_chars)

    def run(self, items, interest, max_items=5, max_chars=300):
        """按业务字数返回消息；网络异常最多重试一次，HTTP 鉴权或参数错误直接上抛。"""
        prompt = self.build_prompt(items, interest, max_items, max_chars)
        last_error = None
        for attempt in (1, 2):
            started = time.time()
            try:
                text = self._request(prompt)
            except (TimeoutError, OSError) as error:
                last_error = error
                print(f"[筛选] 第 {attempt} 次请求失败：{error}", flush=True)
                continue
            elapsed = time.time() - started
            text = text.strip()
            if len(text) > max_chars:
                cut = text[:max_chars]
                index = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"), cut.rfind("\n"))
                text = cut[: index + 1] if index >= 0 else cut
                print(f"[筛选] 输出 {len(text)} 字，已按句子截断到 {max_chars} 字以内", flush=True)
            print(f"[筛选] 完成：{len(text)} 字，用时 {elapsed:.1f}s", flush=True)
            return text
        raise RuntimeError(f"Gemma 调用失败：{last_error}")

    def _request(self, prompt):
        """prompt 为新闻筛选提示词；经 ModelHub 客户端请求并返回模型正文。"""
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.3,
            "max_tokens": 400,
        }
        data = self.client.chat(payload)
        return data["choices"][0]["message"]["content"]
