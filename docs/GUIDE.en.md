# Light Web Archive

[中文完整指南](GUIDE.zh-CN.md) · [安装插件](GUIDE.zh-CN.md#安装插件) · [隐私与安全](GUIDE.zh-CN.md#隐私与安全) · [Download the Windows preview](https://github.com/CyberMist123/light-web-archive/releases/tag/0.2.9)

**Light Web Archive** archives your Xiaohongshu favorites in an Obsidian vault. Browse saved posts, images, videos and comments, search locally, or ask an optional AI provider a question and follow the citations back to your notes. Archiving and keyword search work without an AI key.

Version 0.2.9 lets you choose what a connected AI can see and do. Update in place without renaming the plugin folder. Older managed backends are upgraded automatically on first launch. If you run the backend from source or a custom environment, update it to 0.2.9 as well. Connected AI apps are moved to the new backend automatically. Restart them afterwards. If you pasted the MCP settings yourself, copy them again.

## Getting started

The desktop preview targets **Windows x64**. The interface is primarily in Chinese. Try an empty vault first and keep a backup before using bulk actions.

1. Extract the plugin ZIP from the release above. Put the folder containing `main.js` at `.obsidian/plugins/link-brain-actions/` in your vault.
2. Restart Obsidian and enable **Light Web Archive** (listed as **Link Brain Actions** in version 0.2.6) under **Settings → Community plugins**. On first use, setup can download and run uv, Python, the backend and its dependencies from GitHub and Python package sources. Allow several hundred MB for downloads.
3. Open the plugin settings, check the archive location and choose **继续安装** (Continue setup) to finish installing components including the reader. Sign in to the source platform and select **立即同步** (Sync now).

## Connect an AI with MCP

The following features are available from version 0.2.9. Use **Light Web Archive settings → 05 CLI 与外接 MCP → AI 能做什么** to choose **查资料** (search and read saved posts, without your notes) or **一起看** (also see notes, leave comments and danmaku, and view video frames). Preview, then confirm. Open a scene to change individual permissions. Personal Wiki, other folders, search history and anything that can cost money stay off in both until you turn them on. Reconnect your client if it still shows the previous tool list. Existing client permissions still apply.

| Tool | What it does | Writes and costs |
| --- | --- | --- |
| `read` / `browse` | Read a saved post with its local annotations, or pick a post to browse. | Free |
| `annotations` | List notes, open an unanswered mention with the article, comment, post Bilibili danmaku, reply, or delete your own entries. | Writes local notes only. Free. |
| `timeline` | Read timestamped captions, text in frames, public danmaku or aligned speech. | Free |
| `frame` | Return a frame at `second`, or an image grid for `start` through `end`. | Local ffmpeg is free. Optional `describe: true` can incur vision-model charges and requires model permission for remote clients. |
| `media_job` | Queue local transcription or archive one link, and query the job by ID. | Local clients only. Archives content and can use paid services if configured. |
| `whats_new` | List new notes and danmaku you have written since this AI last read each post, and suggest unread posts on topics it has commented on. Reading history stays in the local vault. | Free. |
| `media_job` with `cowatch` | Turn a video of up to 10 minutes into a timed script of picture, sound, captions, danmaku and notes, returned by `read`. When enabled, up to 3 starred or annotated videos are also processed each night. | Uses your local Antigravity quota. Off by default. |

With **一起看** you can enter a name for the AI. Leave it blank to sign as “AI”. If several AIs are connected, set `LINK_BRAIN_AI_NAME` in the environment of each connection to sign separately. It takes precedence over the name in settings. Write `@name` at the start of an annotation to leave it a mention. Comments, replies and danmaku stay in your local vault and are never posted to Bilibili or Xiaohongshu. Annotation writes are disabled by default. To allow them for a remote client, enable the individual features, then check **留评论和弹幕** on the OAuth approval page  The name is optional. This grant is unchecked by default and separate from topic editing and model access. Click **断开** next to the remote client to revoke its access.

The video timeline uses the timestamps already stored in the archive. CapsWriter needs the **Qwen3-ForcedAligner-0.6B** alignment model for accurate speech timing. Use `python -m link_brain video-timing --dry-run` to list previously transcribed videos that can be processed for timing.

## Permissions and data sharing

- **Files and processes.** The plugin can access files outside the vault and run commands with your user permissions. It uses PowerShell during setup, starts local programs to fetch and index posts, and keeps tools and configuration under `%USERPROFILE%\.link-brain` by default. It lists vault files to locate the catalog and lets you choose additional folders to share.
- **Clipboard and preferences.** Import from clipboard reads text. Copy commands write text or images. Browser local storage remembers layout preferences such as the side panel width.
- **Network and accounts.** Sync contacts Xiaohongshu or, optionally, Bilibili and their media servers. The reader keeps a local login session. Protect your browser profile and plugin settings. API keys saved in the plugin's `data.json` can travel with a vault backup or sync.
- **Optional services.** AI features can send questions, note text, images or audio to your configured providers and may incur charges. Connected MCP clients can read shared content, including folders you select outside the vault. Remote MCP is off by default. Review access before connecting a client.

## 中文快速安装

下载 [Windows 预览版 ZIP](https://github.com/CyberMist123/light-web-archive/releases/download/0.2.9/link-brain-actions-0.2.9.zip)，把解压出的 `link-brain-actions` 文件夹放到测试库的 `.obsidian/plugins/`。重启 Obsidian，在第三方插件里启用。首次启动会联网安装本地后端，进度和后续操作见插件设置。请先用空库试用，避免批量删除。

## License

[MIT + No Capture 1.1 (MITNC-1.1)](../LICENSE) © 2026 CyberMist. This is a source-available license. Third-party components retain their respective licenses. Earlier copies released under MIT remain under MIT.
