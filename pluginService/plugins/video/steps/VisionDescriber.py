"""功能：经统一模型接口描述视频拼图；参数config保留模型配置契约，实际地址取ServiceCatalog。
实现：单类步骤由视频流水线装配，不独立启动服务。
"""
import base64
import re
import time
from pathlib import Path
from services.ModelHub import ModelHub


class VisionDescriber:
    """对拼图逐张调用本机 Gemma，解析出每格的画面描述。"""

    def __init__(self, config, root=None):
        """config：gemma 段。"""
        from kernel.registry.ServiceCatalog import ServiceCatalog
        self.client = ModelHub(ServiceCatalog(root=root) if root is not None else None).client("llm")
        self.model = self.client.config["model"]

    def _ask(self, prompt, image_path):
        """prompt为描述指引、image_path为拼图；经统一模型接口返回文字。"""
        image = base64.b64encode(Path(image_path).read_bytes()).decode("ascii")
        payload = {
            "model": self.model,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image}"}},
                ],
            }],
            "temperature": 0.2,
            "max_tokens": 400,
        }
        try:
            data = self.client.chat(payload)
            return str(data["choices"][0]["message"]["content"]).strip()
        except Exception as error:  # noqa: BLE001
            print(f"[VLM] 拼图失败：{type(error).__name__}: {error}", flush=True)
            return ""

    def describe_sheets(self, sheets, transcript=""):
        """sheets为拼图元数据，transcript保留转写契约；返回逐帧描述和拼图描述列表。"""
        described = []
        sheet_notes = []
        started = time.time()
        for index, sheet in enumerate(sheets):
            times = [f"{moment:.1f}s" for moment, _ in sheet["frames"]]
            prompt = (Path(__file__).resolve().parents[1] / "prompts/FrameDescription.md").read_text(
                encoding="utf-8").format(count=len(times), times="、".join(times))
            text = self._ask(prompt, sheet["path"])
            parsed = []
            for line in text.splitlines():
                match = re.match(r"\s*t?[=＝]?\s*([\d.]+)\s*s?\s*[:：]\s*(.+)", line)
                if match:
                    parsed.append((float(match.group(1)), match.group(2).strip()))
            if not parsed:
                parsed = [(moment, "") for moment, _ in sheet["frames"]]
            by_time = {round(moment, 1): desc for moment, desc in parsed}
            for moment, frame_path in sheet["frames"]:
                described.append({
                    "time": moment,
                    "frame": frame_path,
                    "sheet": sheet["path"],
                    "desc": by_time.get(round(moment, 1), ""),
                })
            sheet_notes.append({"range": sheet["range"], "path": sheet["path"], "desc": text})
            print(f"[VLM] 拼图 {index + 1}/{len(sheets)}（{sheet['range']}）完成", flush=True)
        print(f"[VLM] 全部完成，用时 {time.time() - started:.1f}s", flush=True)
        return described, sheet_notes
