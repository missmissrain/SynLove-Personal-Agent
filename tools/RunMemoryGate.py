"""记忆与主动研究发版门槛：运行 Node 记忆与 Python 主动服务回归，失败即阻塞发布。参数：无。"""

import glob
import os
import shutil
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
from kernel.process.ProcessManager import ProcessManager
NODE_TESTS = [os.path.join("tests", "MemoryRemoteProtocolTests.mjs")]
PYTHON_TESTS = ["ProactiveResearchExecutionTests.py"]


def find_node():
    """依次从环境变量、PATH、常见安装目录找 node；找不到返回 None。"""
    candidate = os.environ.get("CONSOLE_NODE")
    if candidate and os.path.isfile(candidate):
        return candidate
    found = shutil.which("node")
    if found:
        return found
    for pattern in (r"G:\runtimes\node24\*\node.exe", r"C:\Program Files\nodejs\node.exe"):
        for path in sorted(glob.glob(pattern), reverse=True):
            if os.path.isfile(path):
                return path
    return None


def summarize(text, limit=1200):
    """保留失败用例名与断言行，压成一行，供 CI 注解展示。"""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    start = 0
    for index, line in enumerate(lines):
        if "failing tests" in line:
            start = index
    picked = lines[start:] if start else lines[-10:]
    return " / ".join(picked)[:limit]


def annotate(message):
    """在 GitHub Actions 里输出 error 注解；本地运行只是普通打印。"""
    print("::error title=MemoryGate::" + message.replace("\n", "%0A").replace("\r", ""), flush=True)


def main() -> int:
    """跑记忆、图谱和主动研究回归；任一失败返回对应进程退出码。"""
    # Windows 控制台默认是 GBK/cp1252，Node 的 TAP 输出带 ✔/✖，不转 UTF-8 会直接抛 UnicodeEncodeError。
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    node = find_node()
    if node is None:
        annotate("找不到 node，无法执行发版门槛")
        print("GATE_FAIL 找不到 node，无法执行发版门槛")
        return 2
    missing = [name for name in NODE_TESTS if not os.path.isfile(os.path.join(REPO, name))]
    missing += [name for name in PYTHON_TESTS
                if not os.path.isfile(os.path.join(REPO, "tests", name))]
    if missing:
        annotate("缺少测试文件：" + "、".join(missing))
        print("GATE_FAIL 缺少测试文件：" + "、".join(missing))
        return 2
    commands = ([node, "--test", *NODE_TESTS],
                [sys.executable, "-X", "utf8", "-m", "unittest", "discover",
                 "-s", "tests", "-p", PYTHON_TESTS[0]])
    for command in commands:
        print("RUN", " ".join(command), flush=True)
        result = ProcessManager(REPO).run(command)
        stdout = (result.stdout or b"").decode("utf-8", "replace")
        stderr = (result.stderr or b"").decode("utf-8", "replace")
        print(stdout, flush=True)
        if stderr:
            print(stderr, flush=True)
        if result.returncode:
            annotate("回归失败（exit " + str(result.returncode) + "）：" + summarize(stdout + "\n" + stderr))
            print("GATE_FAIL 记忆或主动研究回归失败，禁止发布")
            return result.returncode
    print("GATE_PASS 记忆与主动研究回归通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
