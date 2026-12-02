"""同步项目根目录 fork/ 下各库到 origin/main；整点由 8820 调用。

参数：无。优先走本机反向代理 SYNLOVE_FORK_PROXY（默认 127.0.0.1:7901），失败再直连。
只更新代码工作区，不改生产目录；单个库失败不影响其它库。
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from kernel.process.ProcessManager import ProcessManager  # noqa: E402

FORK = ROOT / "fork"
PROXY = os.environ.get("SYNLOVE_FORK_PROXY") or "http://127.0.0.1:7901"
PROCESS_MANAGER = ProcessManager(ROOT)


def git(repo, *args, proxy=None, timeout=300):
    """repo为仓库，args为参数；proxy为HTTP代理；返回完成结果。"""
    command = ["git", "-C", str(repo)]
    if proxy == "":
        command += ["-c", "http.proxy=", "-c", "https.proxy="]
    elif proxy:
        command += ["-c", "http.proxy=" + proxy, "-c", "https.proxy=" + proxy]
    command += list(args)
    result = PROCESS_MANAGER.run(command, cwd=ROOT, timeout=timeout)
    result.stdout = result.stdout.decode("utf-8", "replace") if isinstance(result.stdout, bytes) else str(result.stdout or "")
    result.stderr = result.stderr.decode("utf-8", "replace") if isinstance(result.stderr, bytes) else str(result.stderr or "")
    return result


def github_url(repo):
    """repo为仓库路径；把 gh-proxy 前缀换成 GitHub 原始地址，失败返回 None。"""
    done = git(repo, "remote", "get-url", "origin")
    url = (done.stdout or "").strip()
    if not url:
        return None
    for prefix in ("https://gh-proxy.com/", "https://ghfast.top/"):
        if url.startswith(prefix):
            return url[len(prefix):]
    return url


def main():
    """无参数；遍历 fork 仓库同步并输出 JSON 摘要。"""
    results = []
    for name in sorted(os.listdir(FORK)) if FORK.is_dir() else []:
        repo = FORK / name
        if not (repo / ".git").is_dir():
            continue
        row = {"name": name}
        # 推送已验证 gh-proxy 直连可用，同步同样先走 origin 直连，再退回代理与 GitHub 原始地址。
        # 服务器环境变量里带 7901 代理时，gh-proxy 会拒绝请求；清空代理直连已验证可用。
        attempts = [("origin-clear-proxy", lambda: git(repo, "fetch", "--quiet", "origin", "main", proxy="")),
                    ("origin-proxy", lambda: git(repo, "fetch", "--quiet", "origin", "main", proxy=PROXY))]
        url = github_url(repo)
        if url and not url.startswith("https://gh-proxy.com/"):
            attempts.append(("github-proxy", lambda: git(repo, "fetch", "--quiet", url, "main", proxy=PROXY)))
        done = None
        for label, action in attempts:
            done = action()
            if done.returncode == 0:
                row["via"] = label
                break
        row["fetch"] = done.returncode
        if done.returncode == 0:
            row["reset"] = git(repo, "reset", "--hard", "FETCH_HEAD").returncode
            git(repo, "clean", "-fdq")
        else:
            row["error"] = (done.stderr or "")[-160:]
        row["head"] = git(repo, "log", "-1", "--oneline").stdout.strip()[:100]
        results.append(row)
    print(json.dumps({"ok": all(item.get("fetch") == 0 for item in results), "results": results},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
