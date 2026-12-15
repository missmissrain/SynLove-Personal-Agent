"""功能：生成离线预演验收截图和请求素材。参数为输出目录；无真实应用或账户。"""
import json
from pathlib import Path
import sys
from secrets import token_hex

from PIL import Image, ImageDraw, ImageFont
from rehearsal.RehearsalPlanner import build_app_prompt


class RehearsalUiFixture:
    """把合成界面绘制为图片，仅在图中放可核对的查看编号。"""

    def create(self, root):
        """root 为现有隔离目录；生成截图及随后在模型中使用的提示词。"""
        marker = "RV-" + token_hex(2).upper()
        image = Image.new("RGB", (720, 400), "#f0f4f9")
        draw = ImageDraw.Draw(image)
        title = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 34)
        text = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 25)
        draw.rounded_rectangle((32, 26, 688, 374), radius=16, fill="#ffffff")
        draw.text((62, 49), "本地登记演示", font=title, fill="#243041")
        draw.text((62, 122), "状态：等待确认", font=text, fill="#243041")
        draw.text((62, 184), "查看编号：" + marker, font=title, fill="#243041")
        draw.rounded_rectangle((419, 283, 648, 343), radius=8, fill="#ce3238")
        draw.text((447, 296), "确认提交", font=text, fill="#ffffff")
        image.save(root / "RehearsalFixture.png")
        prompt = build_app_prompt(Path("<隔离工作区>"), {
            "devices":{"isolatedFixture":{"kind":"windows","note":"只读演示截图"}},
            "forbidActions":["确认提交","签到","发送","支付"],
        }, [{"name":"本地登记演示","device":"isolatedFixture","flow":"确认页面并记录停点"}])
        prompt += "\n本轮只提供一张合成截图。请根据图中可见文字直接输出中文 SKILL.md 正文。准确抄录查看编号、当前状态和按钮名称，明确说明停点。不得声称已点击、提交或发送。技能正文限 260 个汉字左右，用简短条目压缩各节。直接从标题开始，省去开场白和重复总结。未观察到的内容标为未验证。"
        (root / "RehearsalInput.json").write_text(json.dumps({
            "expectedMarker":marker,"prompt":prompt,"fixture":"RehearsalFixture.png",
        },ensure_ascii=False,indent=2),encoding="utf8")


if __name__ == "__main__":
    RehearsalUiFixture().create(Path(sys.argv[1]))
