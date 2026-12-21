# 字字动画 XinGeAPI 插件 · 自动更新仓库

托管 XingGeAPI 图片 / 视频插件的源码与更新包。配合字字动画插件设置面板里的「更新清单 URL」实现在线更新。

## 插件里填的更新清单 URL

- **图片插件**：
  `https://raw.githubusercontent.com/wuxin860960/zzdh-xinge-plugins/main/dist/manifest_image.json?t=1`
- **视频插件**：
  `https://raw.githubusercontent.com/wuxin860960/zzdh-xinge-plugins/main/dist/manifest_video.json?t=1`

填其中一个，点「检查插件更新」；发现新版本后点「立即更新」，重启字字动画生效。

> 末尾的 `?t=1` 不用管：插件在 v2.0.3 起会自动把 `t=` 后面的值替换成当前时间戳，绕过 GitHub raw 的 CDN 缓存，保证每次检查都拿到最新清单。

## 更新流程（全自动）

```
改 image/ 或 video/ 下的源码 → git push → GitHub Actions 自动打包
→ 版本号 +1 写回 main.py → 生成 dist/*.zip 和 manifest_*.json → 提交回仓库
→ 插件点「检查更新」→ 下载 zip 覆盖 → 重启生效
```

每次 push 只改了一个插件，另一个插件的版本号也会 +1（脚本统一处理）。如果只想更新某一个，可手动跑脚本后单独提交。

## 目录说明

| 路径 | 作用 |
|---|---|
| `image/` | 图片插件源码（main.py / info.json / ui/） |
| `video/` | 视频插件源码 |
| `dist/` | 自动生成的 zip 与 manifest（**不要手改**） |
| `build.py` | 打包脚本：版本递增 + 打包 + 算 sha256 + 生成清单 |
| `.github/workflows/release.yml` | push 自动触发打包 |

## 清单格式

```json
{
  "version": "2.0.1",
  "changelog": "image 插件自动构建 2.0.1（commit xxxxxxxx）",
  "download_url": "https://raw.githubusercontent.com/.../dist/xinge_image_plugin.zip?t=xxxxxxxx",
  "sha256": "..."
}
```

字段与插件更新器完全对应，`download_url` 带 commit 前缀避免 CDN 缓存。

## 注意事项

1. **zip 不含 config / db / __pycache__**：更新只覆盖插件代码，不会冲掉你的 API Key 和任务日志。
2. **版本号同步**：`build.py` 会把新版本写回 `main.py` 的 `_PLUGIN_VERSION`，所以更新后本地版本号会跟着变，不会反复提示更新。
3. **CDN 缓存**：push 完等 1-2 分钟再点检查；清单 URL 末尾的 `?t=1` 可手动改成 `?t=2`、`?t=3`… 强制破缓存。
4. **私有仓库不可用**：raw 直链必须仓库是 public，否则插件拉取会 404。本仓库为 public。
5. **安全**：清单带 sha256 校验，zip 被篡改会拒绝安装。
