# -*- coding: utf-8 -*-
"""通过 GitHub REST API 把本仓库的内容推成一个私有仓库的首次提交。

为什么不用 `git push`：
    这台机器 **github.com:443 不通**（网页 / codeload / raw 全部超时），
    只有 `api.github.com`（HTTP 200）和 `ssh.github.com:443`（可握手）可达。
    所以在当前网络下，走 API 上传是唯一能全自动跑完的路径；SSH 只是备用。

用法（在项目根目录执行）：
    set GITHUB_TOKEN=ghp_xxxxxxxx
    .venv\\Scripts\\python.exe tools\\push_to_github.py --repo ashare-lab

    # 也可以直接把 token 传进来（会留在命令历史里，不如环境变量干净）
    .venv\\Scripts\\python.exe tools\\push_to_github.py --token ghp_xxx --repo ashare-lab

token 权限：classic PAT 勾 `repo` 即可（建私有仓库 + 写内容）。

脚本做的事：
    1. GET /user 确认身份
    2. 仓库不存在就 POST /user/repos 建一个 private 仓库（已存在则复用，不覆盖）
    3. 把 `git ls-files` 里的每个文件 POST 成 blob（8 线程）
    4. 组 tree → 建 root commit → 建 refs/heads/main
    5. 本地 `git remote add origin git@github.com:<login>/<repo>.git`（SSH 走 443，见 ~/.ssh/config）
    6. 打印仓库地址
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

BASE = "https://api.github.com"
TIMEOUT = 45


def _session(token: str) -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "ashare-lab-uploader",
    })
    return s


def _call(s: requests.Session, method: str, path: str, **kw):
    url = path if path.startswith("http") else BASE + path
    r = s.request(method, url, timeout=TIMEOUT, **kw)
    if r.status_code >= 400:
        try:
            body = r.json()
            msg = body.get("message", "")
            errs = body.get("errors")
            detail = f"{msg}" + (f" | {errs}" if errs else "")
        except Exception:  # noqa: BLE001
            detail = r.text[:300]
        raise SystemExit(f"[{method} {path}] HTTP {r.status_code}: {detail}")
    return r.json() if r.text else {}


def _ls_files(root: str) -> list[str]:
    """优先用 git ls-files（=.gitignore 已经过滤过的清单）；不在 git 仓库里就退化成遍历。"""
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True)
        files = [p for p in out.stdout.decode("utf-8").split("\0") if p]
        if files:
            return files
    except Exception:  # noqa: BLE001
        pass
    print("!! 拿不到 git ls-files，退回全目录遍历（会包含被忽略的文件，慎用）")
    skip = {".git", ".venv", "__pycache__", "data"}
    out = []
    for d, dirs, fs in os.walk(root):
        dirs[:] = [x for x in dirs if x not in skip]
        for f in fs:
            p = os.path.relpath(os.path.join(d, f), root).replace("\\", "/")
            out.append(p)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--token", default=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    ap.add_argument("--repo", default="ashare-lab")
    ap.add_argument("--desc", default="A股量化终端：行情分析 / 策略回测 / 参数寻优 / 批量选股 / 自选股 / 板块资金（本地 Flask + ECharts）")
    ap.add_argument("--branch", default="main")
    ap.add_argument("--dry-run", action="store_true", help="只列文件、不调 API")
    args = ap.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    os.chdir(root)
    files = _ls_files(root)
    total = sum(os.path.getsize(f) for f in files if os.path.exists(f))
    print(f"本地待上传：{len(files)} 个文件，{total / 1024 / 1024:.2f} MB")
    if args.dry_run:
        for f in files:
            print("  ", f)
        return 0
    if not args.token:
        print("缺少 token：请 set GITHUB_TOKEN=... 或传 --token", file=sys.stderr)
        return 2

    s = _session(args.token)
    me = _call(s, "GET", "/user")
    login = me["login"]
    print(f"身份：{login}")

    # 2. 仓库
    repo_path = f"/repos/{login}/{args.repo}"
    exists = True
    try:
        info = _call(s, "GET", repo_path)
    except SystemExit as e:
        if "HTTP 404" not in str(e):
            raise
        exists = False
        info = _call(s, "POST", "/user/repos", json={
            "name": args.repo, "private": True, "description": args.desc,
            "auto_init": False, "has_issues": True, "has_wiki": False,
        })
        print(f"已创建私有仓库：{info['full_name']}（private={info['private']}）")
    if exists:
        print(f"仓库已存在，复用：{info['full_name']}（private={info['private']}）")

    # 3. blob（并发）
    def make_blob(rel: str):
        with open(rel, "rb") as fh:
            content = base64.b64encode(fh.read()).decode("ascii")
        data = _call(s, "POST", f"{repo_path}/git/blobs", json={"content": content, "encoding": "base64"})
        return rel, data["sha"]

    print("上传文件内容 …")
    entries = []
    done = 0
    errors = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(make_blob, f): f for f in files}
        for fu in as_completed(futs):
            f = futs[fu]
            try:
                rel, sha = fu.result()
                entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": sha})
                done += 1
                if done % 20 == 0 or done == len(files):
                    print(f"  {done}/{len(files)}")
            except Exception as e:  # noqa: BLE001
                errors.append((f, str(e)[:200]))
    if errors:
        print("以下文件上传失败：", file=sys.stderr)
        for f, e in errors:
            print(f"  {f}: {e}", file=sys.stderr)
        return 3
    entries.sort(key=lambda x: x["path"])

    # 4. tree → commit → ref
    tree = _call(s, "POST", f"{repo_path}/git/trees", json={"tree": entries})
    print(f"tree 建好：{tree['sha'][:10]}（{len(entries)} 项）")
    commit = _call(s, "POST", f"{repo_path}/git/commits", json={
        "message": "初始提交：A股量化终端（行情/回测/寻优/选股/自选股同历/板块资金）\n\n"
                   f"本地 {len(files)} 个文件，行情数据与 .venv 不入库。",
        "tree": tree["sha"],
        "parents": [],
    })
    print(f"commit 建好：{commit['sha'][:10]}")
    _call(s, "POST", f"{repo_path}/git/refs", json={
        "ref": f"refs/heads/{args.branch}", "sha": commit["sha"],
    })
    print(f"分支 {args.branch} 指向该提交")

    # 5. 本地 remote（SSH 走 443，见 ~/.ssh/config）
    ssh_url = f"git@github.com:{login}/{args.repo}.git"
    subprocess.run(["git", "remote", "remove", "origin"], capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", ssh_url], check=False)
    subprocess.run(["git", "branch", "-M", args.branch], check=False)
    subprocess.run(["git", "fetch", "origin"], capture_output=True)

    # 6. 让本地 HEAD 与远端同源：API 建的提交是独立 root，本地也有一个 root，
    #    两者内容相同但不是同一条历史。tree 一致时直接把本地分支指到远端提交，
    #    `git status` 仍然是干净的，之后 commit + push 就能正常接上。
    def _tree(ref: str) -> str:
        r = subprocess.run(["git", "rev-parse", f"{ref}^{{tree}}"], capture_output=True, text=True)
        return r.stdout.strip()

    local_tree, remote_tree = _tree("HEAD"), _tree(f"origin/{args.branch}")
    if local_tree and local_tree == remote_tree:
        subprocess.run(["git", "reset", "--hard", f"origin/{args.branch}"], capture_output=True)
        print(f"本地已对齐远端提交（tree {local_tree[:10]} 一致）")
    else:
        print(f"!! 本地 tree({local_tree[:10]}) 与远端({remote_tree[:10]}) 不一致，没有自动重置。"
              f"需要时手动：git reset --hard origin/{args.branch}")

    print("\n完成：")
    print(f"  页面   {info['html_url']}")
    print(f"  SSH    {ssh_url}")
    print(f"  HTTPS  {info['clone_url']}（本机 443 不通，clone 请用 SSH 或网页下载 zip）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
