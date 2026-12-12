"""功能：将文件和音频指令的正文与持久去重凭据分离，禁止文件字节进入历史数据库。

注册参数无；默认只保留指令标识、类型、期限及正文摘要，实际正文由短期内存持有。
传输历史另存文件名、来源机器、目标机器，不复用命令执行日志。
"""
import hashlib
import json


class CommandPrivacy:
    """提供确定性的无正文持久表示，重启后禁止重放缺少正文的指令。"""

    @staticmethod
    def is_private(command):
        """command为命令对象；文件、二进制文件及音频命令均不保存正文。"""
        return command.get("type") in ("file", "file_stream", "audio")

    @staticmethod
    def stored_command(command):
        """command为完整命令；返回可比对的摘要凭据，不含路径或文件正文。"""
        if not CommandPrivacy.is_private(command):
            return command
        text = json.dumps(command, sort_keys=True, ensure_ascii=True)
        return {key: value for key, value in {
            "id": command["id"], "type": command["type"],
            "expiresAt": command.get("expiresAt"), "private": True,
            "fingerprint": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        }.items() if value is not None}
