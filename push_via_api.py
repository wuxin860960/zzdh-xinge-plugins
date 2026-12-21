"""用 gh api 推送所有文件到 GitHub（绕过 git push 的代理 SSL 问题）。"""
import base64
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = "wuxin860960/zzdh-xinge-plugins"
SKIP = {".git", "__pycache__"}
BINARY_SUFFIXES = {".zip", ".png", ".jpg", ".ico"}


def api(method, endpoint, payload=None):
    args = ["gh", "api", "--method", method, endpoint]
    if payload is not None:
        args += ["--input", "-"]
    result = subprocess.run(
        args,
        input=json.dumps(payload, ensure_ascii=False) if payload is not None else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if result.returncode != 0:
        raise RuntimeError(f"{method} {endpoint} 失败:\n{result.stderr}\n{result.stdout}")
    return json.loads(result.stdout) if result.stdout.strip() else {}


def push_file(rel_path):
    full = ROOT / rel_path
    data = full.read_bytes()
    content = base64.b64encode(data).decode("ascii")
    endpoint = f"repos/{REPO}/contents/{rel_path}"
    payload = {
        "message": f"add {rel_path}",
        "content": content,
        "branch": "main",
    }
    # 若文件已存在需带 sha
    try:
        existing = api("GET", endpoint)
        if isinstance(existing, dict) and existing.get("sha"):
            payload["sha"] = existing["sha"]
    except RuntimeError:
        pass
    api("PUT", endpoint, payload)
    print(f"PUSHED {rel_path} ({len(data)}B)")


def delete_file(rel_path):
    endpoint = f"repos/{REPO}/contents/{rel_path}"
    try:
        existing = api("GET", endpoint)
    except RuntimeError:
        return
    if isinstance(existing, dict) and existing.get("sha"):
        api("DELETE", endpoint, {
            "message": f"remove {rel_path}",
            "sha": existing["sha"],
            "branch": "main",
        })
        print(f"DELETED {rel_path}")


if __name__ == "__main__":
    delete_file("_push_test.md")
    files = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        if any(part in SKIP for part in path.relative_to(ROOT).parts):
            continue
        if rel.startswith(".git/"):
            continue
        files.append(rel)
    for rel in files:
        push_file(rel)
    print(f"\n完成：共推送 {len(files)} 个文件")
