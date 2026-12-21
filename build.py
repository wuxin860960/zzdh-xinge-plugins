"""自动打包插件并生成更新清单。

每次 push 后由 GitHub Actions 调用：
1. 读取 image/main.py 和 video/main.py 的 _PLUGIN_VERSION，patch 位 +1
2. 把新版本号写回 main.py（保证用户更新后本地版本号同步）
3. 把插件源码打包成 dist/*.zip（不含 config / db / __pycache__）
4. 计算 sha256，生成 dist/manifest_*.json

清单 URL（插件里填这个）：
  https://raw.githubusercontent.com/wuxin860960/zzdh-xinge-plugins/main/dist/manifest_image.json
  https://raw.githubusercontent.com/wuxin860960/zzdh-xinge-plugins/main/dist/manifest_video.json
"""

import hashlib
import json
import os
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE_URL = "https://raw.githubusercontent.com/wuxin860960/zzdh-xinge-plugins/main/dist"
EXCLUDE_NAMES = {"config.json", "plugin_config.json"}
EXCLUDE_SUFFIXES = (".db", ".pyc", ".tmp")
COMMIT_SHA = os.environ.get("GITHUB_SHA", "local")[:8]


def bump_version(py_path):
    text = py_path.read_text(encoding="utf-8")
    match = re.search(r'_PLUGIN_VERSION\s*=\s*"(\d+\.\d+\.\d+)"', text)
    if not match:
        raise RuntimeError(f"未找到 _PLUGIN_VERSION: {py_path}")
    current = match.group(1)
    major, minor, patch = (int(x) for x in current.split("."))
    new_version = f"{major}.{minor}.{patch + 1}"
    text = text[: match.start(1)] + new_version + text[match.end(1) :]
    py_path.write_text(text, encoding="utf-8")
    return new_version


def make_zip(source_dir, output_zip):
    with zipfile.ZipFile(output_zip, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(source_dir.rglob("*")):
            if not file.is_file():
                continue
            rel = file.relative_to(source_dir)
            rel_str = rel.as_posix()
            if rel.name in EXCLUDE_NAMES:
                continue
            if any(part == "__pycache__" for part in rel.parts):
                continue
            if rel.suffix.lower() in EXCLUDE_SUFFIXES:
                continue
            if rel_str.startswith("dist/") or rel_str.startswith(".git/"):
                continue
            archive.write(file, rel_str)


def build(kind, zipname):
    source = ROOT / kind
    main_py = source / "main.py"
    version = bump_version(main_py)

    zip_path = ROOT / "dist" / zipname
    make_zip(source, zip_path)
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()

    manifest = {
        "version": version,
        "changelog": f"{kind} 插件自动构建 {version}（commit {COMMIT_SHA}）",
        "download_url": f"{BASE_URL}/{zipname}?t={COMMIT_SHA}",
        "sha256": digest,
    }
    manifest_path = ROOT / "dist" / f"manifest_{kind}.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[{kind}] version={version} sha256={digest[:16]} zip={zip_path.stat().st_size}B")


if __name__ == "__main__":
    (ROOT / "dist").mkdir(exist_ok=True)
    build("image", "xinge_image_plugin.zip")
    build("video", "xinge_video_plugin.zip")
