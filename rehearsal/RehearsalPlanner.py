"""预演提示词组装（使用画像版）：把本轮要预演的软件清单、设备、红线与产出要求拼成一条指令。

参数 root 为仓库根目录；config 为预演配置；targets 为本轮软件列表；profile_text 为画像摘要。
"""
from pathlib import Path

PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "RehearsalApp.md"


def build_app_prompt(root, config, targets, profile_text=""):
    """root为仓库根目录，config为预演配置，targets为软件列表，profile_text为画像；返回提示词。"""
    root = Path(root)
    forbid = "、".join(config.get("forbidActions") or ["支付", "提交订单", "删除"])
    devices = config.get("devices") or {}
    device_lines = "\n".join("- `%s`（%s）：%s" % (name, (item or {}).get("kind", "windows"),
                                                  (item or {}).get("note", ""))
                            for name, item in devices.items()) or "- 未登记设备"
    target_lines = []
    for index, item in enumerate(targets, 1):
        target_lines.append(
            "%d. **%s** ｜ 设备 `%s` ｜ 典型流程：%s ｜ 近 %d 次提及" % (
                index, item["name"], item["device"], item.get("flow") or "自行选择最有代表性的流程",
                int(item.get("hits") or 0)))
    skill_root = root / str(config.get("skillRoot") or "runtime/dsh/rehearsalSkills")
    text = PROMPT_PATH.read_text(encoding="utf-8").format(forbid=forbid, devices=device_lines,
                           targets="\n".join(target_lines),
                           limit=int(config.get("maxAppsPerRound") or 2),
                           skill_root=str(skill_root))
    if profile_text:
        text += "\n## 主人的画像（只用来选路径）\n" + profile_text[:1200] + "\n"
    return text
