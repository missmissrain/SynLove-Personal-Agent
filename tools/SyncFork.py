"""同步项目根目录 fork/ 下各库到 origin/main；整点由 8820 调用。

参数：无。优先走本机反向代理 SYNLOVE_FORK_PROXY（默认 127.0.0.1:7901），失败再直连。
只更新代码工作区，不改生产目录；单个库失败不影响其它库。
"""
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FORK = ROOT / "fork"
PROXY = os.environ.get("SYNLOVE_FORK_PROXY") or "http://127.0.0.1:7901"


def git(repo, *args, proxy=None, timeout=300):
    """repo为仓库，args为参数；proxy为HTTP代理；返回完成结果。"""
    command = ["git", "-C", str(repo), "-c", "credential.helper="]
    if proxy:
        command += ["-c", "http.proxy=" + proxy, "-c", "https.proxy=" + proxy]
    command += list(args)
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=env)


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
        url = github_url(repo)
        done = git(repo, "fetch", "--quiet", url, "main", proxy=PROXY) if url else None
        if done is None or done.returncode != 0:
            done = git(repo, "fetch", "--quiet", url, "main") if url else None
        if done is None or done.returncode != 0:
            done = git(repo, "fetch", "--quiet", "origin", proxy=PROXY)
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
