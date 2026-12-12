"""软件定位器：只读查找本设备软件，不把PATH缺失等同于未安装，不自动安装或运行候选文件。

参数config为可选配置文件，默认config/softwarePaths.json；max_seconds默认6秒，max_entries默认12000项。
配置paths按软件名指定绝对路径列表，roots指定额外搜索目录；不接收远程命令或凭据。
"""
import argparse
import json
import os
import re
import shutil
import time
from pathlib import Path
from kernel.process.ProcessLaunch import ProcessTimeout, run_hidden


class SoftwareLocator:
    """统一搜索显式配置、PATH、Windows注册表、运行进程与常见版本安装目录。"""

    def __init__(self, config=None, max_seconds=6, max_entries=12000):
        """config为本机配置路径；时间和目录项预算限制查询成本，不全盘扫描。"""
        self.config = Path(config) if config else Path(__file__).resolve().parents[4] / "config/softwarePaths.json"
        self.max_seconds, self.max_entries = max_seconds, max_entries

    def find_software(self, name):
        """name为软件命令名或产品名；返回候选文件、来源和搜索范围，候选未自动执行验证。"""
        if not isinstance(name, str) or not re.fullmatch(r"[\w .+-]{1,80}", name) or name in (".", ".."):
            raise ValueError("软件名称须为1至80个字母、数字、中文、空格或点横线，不可传入命令和路径")
        started = time.monotonic()
        key = Path(name).stem.casefold()
        config = {}
        if self.config.is_file():
            config = json.loads(self.config.read_text(encoding="utf-8-sig"))
        rows, seen, scopes, errors = [], set(), [], []
        limited = False

        def add_candidate(raw, source):
            """raw为候选路径，source为只读来源；只登记真实文件，不跟随快捷方式或运行软件。"""
            try:
                path = Path(os.path.expandvars(str(raw).strip('"'))).expanduser()
                if not path.is_absolute() or not path.is_file():
                    return
                ident = str(path).casefold() if os.name == "nt" else str(path)
                if ident in seen:
                    return
                seen.add(ident)
                rows.append({"path": str(path), "source": source,
                             "kind": path.suffix.lower() or "executable", "verified": False})
            except OSError:
                return

        for path in config.get("paths", {}).get(name, config.get("paths", {}).get(key, [])):
            add_candidate(path, "config")
        scopes.append("config")
        # 桌面产品管理的CLI是同一产品的正式入口，先于遗留npm垫片。
        if key == "opencode":
            managed = Path(os.environ.get("APPDATA", "")) / "ai.opencode.desktop/cli"
            def version_key(path):
                """path为版本化CLI；按数字版本排序，避免2.10排在2.9之前。"""
                return tuple(int(v) for v in re.findall(r"\d+", path.parent.name))
            for path in sorted(managed.glob("*/opencode-cli.exe"), key=version_key, reverse=True):
                add_candidate(path, "managedCli")
            local = Path(os.environ.get("LOCALAPPDATA", ""))
            add_candidate(local / "Programs/@opencode-aidesktop/resources/opencode-cli.exe", "managedCli")
        for suffix in ("", ".exe", ".cmd", ".bat", ".ps1"):
            found = shutil.which(name + suffix)
            if found:
                add_candidate(found, "PATH")
        # 用户PATH和系统PATH可能在服务启动后变更，不能只看当前进程继承的PATH。
        roots = list(config.get("roots", []))
        if os.name == "nt":
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                    try:
                        with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\App Paths", 0,
                                            winreg.KEY_READ | view) as branch:
                            for index in range(winreg.QueryInfoKey(branch)[0]):
                                sub = winreg.EnumKey(branch, index)
                                if Path(sub).stem.casefold() == key:
                                    with winreg.OpenKey(branch, sub) as item:
                                        add_candidate(winreg.QueryValueEx(item, "")[0], "registry:AppPaths")
                    except OSError:
                        pass
                    try:
                        with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall", 0,
                                            winreg.KEY_READ | view) as branch:
                            for index in range(winreg.QueryInfoKey(branch)[0]):
                                with winreg.OpenKey(branch, winreg.EnumKey(branch, index)) as item:
                                    try:
                                        label = winreg.QueryValueEx(item, "DisplayName")[0]
                                        if key not in str(label).casefold():
                                            continue
                                        try:
                                            roots.append(winreg.QueryValueEx(item, "InstallLocation")[0])
                                        except OSError:
                                            pass
                                        try:
                                            icon = winreg.QueryValueEx(item, "DisplayIcon")[0]
                                            raw = str(icon).rsplit(",", 1)[0].strip('"')
                                            # 图标文件不能当作可执行程序。
                                            if Path(raw).suffix.lower() == ".exe":
                                                add_candidate(raw, "registry:Uninstall")
                                        except OSError:
                                            pass
                                    except OSError:
                                        continue
                    except OSError:
                        pass
            for hive, sub in ((winreg.HKEY_CURRENT_USER, "Environment"),
                              (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
                try:
                    with winreg.OpenKey(hive, sub) as item:
                        for folder in winreg.QueryValueEx(item, "Path")[0].split(";"):
                            for suffix in ("", ".exe", ".cmd", ".bat", ".ps1"):
                                add_candidate(Path(os.path.expandvars(folder)) / (name + suffix), "registry:PATH")
                except OSError:
                    pass
            scopes.extend(["registry:AppPaths", "registry:Uninstall", "registry:PATH"])
            # 固定脚本不拼入用户输入；只取进程路径，进程参数和环境中的密钥不进入结果。
            script = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                      "@(Get-CimInstance Win32_Process | Select-Object -ExpandProperty ExecutablePath -Unique)"
                      "| ConvertTo-Json -Compress")
            try:
                result = run_hidden(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                    capture_output=True, timeout=2)
                if result.returncode:
                    raise OSError("进程路径探测失败")
                paths = json.loads(result.stdout.decode("utf-8-sig"))
                for path in ([paths] if isinstance(paths, str) else paths or []):
                    if path and Path(path).stem.casefold() == key:
                        add_candidate(path, "runningProcess")
            except (OSError, ValueError, TimeoutError, ProcessTimeout):
                errors.append("runningProcess:unavailable")
            scopes.append("runningProcess")
        local, roaming = os.environ.get("LOCALAPPDATA", ""), os.environ.get("APPDATA", "")
        roots.extend(filter(None, [str(Path(local) / "Programs") if local else "",
                                  str(Path(local) / "OpenAI") if local else "",
                                  str(Path(local) / "Microsoft/WinGet/Packages") if local else "",
                                  str(Path(roaming) / "npm") if roaming else "",
                                  str(Path(local) / key) if local else "",
                                  os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                                  str(Path.home() / ".local/bin"), str(Path.home() / "scoop/apps"),
                                  str(Path.home() / ".bun/bin"),
                                  str(Path.home() / ("." + key))]))
        queue = [(Path(os.path.expandvars(str(path))), 0) for path in dict.fromkeys(roots) if path]
        visited, count = set(), 0
        while queue:
            folder, depth = queue.pop(0)
            if time.monotonic() - started > self.max_seconds or count >= self.max_entries:
                limited = True
                break
            ident = str(folder).casefold()
            if ident in visited:
                continue
            visited.add(ident)
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        count += 1
                        if count >= self.max_entries or time.monotonic() - started > self.max_seconds:
                            limited = True
                            break
                        if entry.is_symlink():
                            continue
                        if entry.is_file() and Path(entry.name).stem.casefold() == key:
                            if Path(entry.name).suffix.lower() in ("", ".exe", ".cmd", ".bat", ".ps1"):
                                add_candidate(entry.path, "installDirectory")
                        elif entry.is_dir() and depth < 5 and entry.name.casefold() not in (
                                "cache", "logs", ".git", "data", "models", "textures"):
                            # 匹配的软件目录优先，避免无关程序耗尽搜索预算。
                            item = (Path(entry.path), depth + 1)
                            if key in entry.name.casefold() or any(
                                    str(folder).casefold().startswith(str(Path(str(root))).casefold()) for root in config.get("roots", [])):
                                queue.insert(0, item)
                            else:
                                queue.append(item)
            except OSError:
                continue
        scopes.append("boundedInstallDirectories")
        # 显式配置优先，其次原生程序，最后才是脚本垫片；CLI适配器还需核对命令名。
        rows.sort(key=lambda row: (row["source"] != "config", row["kind"] != ".exe",
                                   ["config", "PATH", "registry:PATH", "runningProcess",
                                    "registry:AppPaths", "registry:Uninstall", "installDirectory"].index(row["source"])))
        return {"ok": True, "name": name, "state": "found" if rows else "not_found_in_scope",
                "candidates": rows[:20], "scopes": scopes, "limited": limited, "errors": errors,
                "elapsedMs": round((time.monotonic() - started) * 1000),
                "guidance": "候选尚未执行；核实目标设备及CLI用途后用绝对路径验证版本。未找到仅指本次范围，不能断言未安装。"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True)
    parser.add_argument("--config")
    opts = parser.parse_args()
    print(json.dumps(SoftwareLocator(opts.config).find_software(opts.name), ensure_ascii=True))
