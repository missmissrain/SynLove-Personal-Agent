"""功能：把旧提醒、新闻、视频业务数据登记迁到唯一插件服务项。
实现：默认只预览；显式 --apply 时备份原配置、原子替换并输出迁移摘要。
注册参数：--config 为待迁移 JSON 路径；--apply 默认关闭，原数据库文件不移动。
"""

import argparse
import json
import os
from pathlib import Path
import shutil
import time


class MigratePluginDataConfig:
    """仅迁移服务目录字段，保留既有业务数据库及计划状态。"""

    def __init__(self, path):
        """path 为原私有服务目录绝对或相对路径。"""
        self.path = Path(path).resolve()

    def migrate(self, apply=False):
        """apply 为真才写配置；返回旧项、新数据绑定与备份路径。"""
        data = json.loads(self.path.read_text("utf-8-sig"))
        services = data.get("services")
        if not isinstance(services, dict) or not isinstance(services.get("plugins"), dict):
            raise ValueError("配置缺少 services.plugins")
        old = {name: services.get(name, {}) for name in ("reminders", "digest", "video")}
        current = services["plugins"]
        binding = dict(current.get("pluginData") or {})
        for name, source in (("reminders", old["reminders"]), ("news", old["digest"]),
                             ("video", old["video"])):
            if source and name not in binding:
                entry = {key: source[key] for key in ("databasePath", "businessConfigPath",
                                                       "dataDir", "workDir") if source.get(key)}
                if source.get("implementation") == "backend" or source.get("backendRoot"):
                    entry["root"] = source.get("backendRoot") or "../backend-service/businessRuntime"
                binding[name] = entry
        if "video" not in binding and current.get("videoDataRoot"):
            binding["video"] = {"root": current["videoDataRoot"],
                                "businessConfigPath": current.get("videoConfigPath")
                                or "videoDigest/config/videoDigest.json",
                                "workDir": current.get("videoWorkDir") or "runtime/videoService"}
        for name in ("reminders", "news", "video"):
            binding.setdefault(name, {})
        current["pluginData"] = binding
        for key in ("videoDataRoot", "videoConfigPath", "videoWorkDir"):
            current.pop(key, None)
        for key in old:
            services.pop(key, None)
        summary = {"config": str(self.path), "removed": [name for name in old if old[name]],
                   "pluginData": binding, "applied": bool(apply), "backup": None}
        if apply:
            backup = self.path.with_name(self.path.name + ".beforePluginData." +
                                         time.strftime("%Y%m%d%H%M%S") + ".bak")
            shutil.copy2(self.path, backup)
            temp = self.path.with_name(self.path.name + ".pluginData.tmp")
            try:
                temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")
                os.replace(temp, self.path)
            finally:
                temp.unlink(missing_ok=True)
            summary["backup"] = str(backup)
        return summary

    @staticmethod
    def run():
        """无参数；解析命令行并输出可审查的 JSON 摘要。"""
        parser = argparse.ArgumentParser()
        parser.add_argument("--config", required=True)
        parser.add_argument("--apply", action="store_true")
        args = parser.parse_args()
        print(json.dumps(MigratePluginDataConfig(args.config).migrate(args.apply),
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    MigratePluginDataConfig.run()
