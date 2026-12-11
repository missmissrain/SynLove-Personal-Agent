"""功能：通过 Models 服务查看或切换默认模型，并可选重启微信链路。
实现：只调用 ModelHub HTTP 和项目统一重启脚本，不直接读写模型配置。
注册参数：ServiceCatalog 提供 ModelHub 地址；--restart 表示切换后重启。
用法：python switch_model.py [provider model] [--restart]。
"""
import sys
from pathlib import Path

from kernel.process.ProcessManager import ProcessManager
from kernel.registry.ServiceCatalog import ServiceCatalog
from services.ModelHubGateway import ModelHubGateway

ROOT = Path(__file__).resolve().parent


def main(argv):
    """argv 为命令行参数；查询或切换默认模型，按需执行统一重启。"""
    args = [item for item in argv if item != "--restart"]
    if len(args) not in (0, 2):
        print(__doc__)
        return 1
    try:
        hub = ModelHubGateway(ServiceCatalog(root=ROOT).get_service("modelhub"))
        if args:
            result = hub.set_default(args[0], args[1])
            if result.get("ok") is not True:
                raise RuntimeError("模型服务未确认写入")
            print("已切换默认模型 → %s / %s" % tuple(args))
        else:
            config = hub.models()
            default = config.get("default") or {}
            print("当前默认：%s / %s" % (default.get("provider"), default.get("model")))
            for provider in config.get("providers") or []:
                print("[%s] %s" % (provider["id"], ", ".join(
                    row["id"] for row in provider.get("models") or [])))
        if "--restart" in argv:
            result = ProcessManager(ROOT).run(
                [sys.executable, str(ROOT / "tools" / "RestartStack.py")], cwd=ROOT, timeout=1800)
            return result.returncode
        return 0
    except Exception as error:
        print("模型操作失败：%s" % error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
