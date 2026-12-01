"""功能：服务目录的只读合并视图——端口、超时、健康地址、守护任务。

实现：以 services/ServiceRegistry 为权威端口来源，叠加 config/watchdog.json 的
     健康地址与计划任务名；每次查询解析当前环境覆盖，配置错误直接上报。
注册参数：root 为仓库根；registry 可注入已构造的 ServiceRegistry（便于测试）。
"""

import json
from pathlib import Path
from kernel.transport.HttpJson import split_url


class ServiceCatalog:
    """端口与健康信息的唯一查询入口；不启动进程、不探活。"""

    def __init__(self, root, registry=None, watchdog=None):
        """root 为仓库根；registry 为注册表；watchdog 可注入守护策略配置。"""
        self.root = Path(root)
        if registry is None:
            from services.ServiceRegistry import ServiceRegistry
            registry = ServiceRegistry()
        self.registry = registry
        self.watchdog = watchdog

    def watchdog_config(self):
        """无参数；统一读取守护频率与服务选择，允许注入空配置。"""
        if self.watchdog is not None:
            return dict(self.watchdog)
        path = self.root / "config" / "watchdog.json"
        return json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}

    def _watchdog_entries(self):
        """无参数；读取看门狗配置，返回 {name: entry}。"""
        data = self.watchdog_config()
        return {str(row.get("name")): row for row in data.get("services", []) if row.get("name")}

    def watched_services(self):
        """无参数；解析守护目标，禁用条目跳过，外部服务清除本机重启任务。"""
        result = []
        for name, row in self._watchdog_entries().items():
            entry = self.get(name)
            if entry.get("management") == "disabled":
                continue
            task = "" if entry.get("management") == "external" else entry.get("task", "")
            result.append({**row, **entry, "name": name, "url": entry.get("health", ""), "task": task})
        return result

    def services(self):
        """无参数；返回完整服务配置与健康、计划任务元数据。"""
        names = dict.fromkeys([*getattr(self.registry, "DEFAULTS", {}),
                              *getattr(self.registry, "data", {}).get("services", {}),
                              *self._watchdog_entries()])
        return {name: self.get(name) for name in names}

    def get(self, name):
        """name 为服务名；返回当前目录项，未知服务及错误配置由注册表显式拒绝。"""
        row = self._watchdog_entries().get(name, {})
        registered = (name in getattr(self.registry, "DEFAULTS", {}) or
                      name in getattr(self.registry, "data", {}).get("services", {}))
        if row and not registered:
            url = row.get("url") or ""
            parsed = split_url(url)
            default_port = {"https": 443, "http": 80}.get(parsed.scheme)
            port = row.get("port") or parsed.port or default_port
            return {**row, "port": port, "health": url, "source": "watchdog"}
        service = dict(self.registry.get_service(name))
        path = service.get("healthPath") or "/health"
        health = path
        if not split_url(path).scheme:
            health = service.get("baseURL", "").rstrip("/") + "/" + path.lstrip("/")
        return {**service, "health": health, "task": service.get("task", row.get("task", "")),
                "source": "registry"}

    def port(self, name):
        """name 为服务名；返回已登记端口，错误配置直接上报。"""
        return self.get(name).get("port")

    def health_url(self, name):
        """name 为服务名；返回健康检查地址，错误配置直接上报。"""
        entry = self.get(name)
        if entry.get("health"):
            return entry["health"]
        port = entry.get("port")
        return "http://127.0.0.1:%s/health" % port if port else ""
