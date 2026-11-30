"""功能：服务目录的只读合并视图——端口、超时、健康地址、守护任务。

实现：以 services/ServiceRegistry 为权威端口来源，叠加 config/watchdog.json 的
     健康地址与计划任务名；同一服务出现分歧时以注册表为准并记录 hint。
注册参数：root 为仓库根；registry 可注入已构造的 ServiceRegistry（便于测试）。
"""

import json
from pathlib import Path


class ServiceCatalog:
    """端口与健康信息的唯一查询入口；不启动进程、不探活。"""

    def __init__(self, root, registry=None):
        """root 为仓库根；registry 为可选 ServiceRegistry 实例。"""
        self.root = Path(root)
        if registry is None:
            from services.ServiceRegistry import ServiceRegistry
            registry = ServiceRegistry()
        self.registry = registry
        self._services = None

    def _watchdog_entries(self):
        """无参数；读取看门狗配置，返回 {name: entry}。"""
        path = self.root / "config" / "watchdog.json"
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return {str(row.get("name")): row for row in data.get("services", []) if row.get("name")}

    def services(self):
        """无参数；返回完整服务配置与健康、计划任务元数据。"""
        if self._services is not None:
            return self._services
        result = {}
        watchdog = self._watchdog_entries()
        for name, row in watchdog.items():
            port = row.get("port")
            url = row.get("url") or ""
            if port is None and "://" in url:
                port = int(url.split(":")[2].split("/")[0])
            result[name] = {"port": port, "baseURL": "", "timeoutSeconds": None,
                            "health": url, "healthPath": "", "task": row.get("task") or "",
                            "source": "watchdog"}
        for name in getattr(self.registry, "DEFAULTS", {}):
            try:
                service = self.registry.get_service(name)
            except Exception:  # noqa: BLE001
                continue
            entry = result.setdefault(name, {})
            # 注册表是配置唯一来源，看门狗只提供运行期的探活目标与任务名。
            entry.update(dict(service))
            entry.update({"port": service.get("port"),
                          "health": service.get("healthPath") or entry.get("health", ""),
                          "task": entry.get("task", ""), "source": "registry"})
        self._services = result
        return result

    def get(self, name):
        """name 为服务名；返回目录项，未知服务抛 KeyError。"""
        services = self.services()
        if name not in services:
            raise KeyError("未登记的服务：" + str(name))
        return services[name]

    def port(self, name):
        """name 为服务名；返回端口，未登记返回 None。"""
        return self.services().get(name, {}).get("port")

    def health_url(self, name):
        """name 为服务名；返回健康检查地址，未登记返回空串。"""
        entry = self.services().get(name, {})
        if entry.get("health"):
            return entry["health"]
        port = entry.get("port")
        return "http://127.0.0.1:%s/health" % port if port else ""
