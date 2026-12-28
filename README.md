# Light Web Archive

[中文完整指南](README.zh-CN.md) · [安装插件](README.zh-CN.md#安装插件) · [隐私与安全](README.zh-CN.md#隐私与安全) · [Download the Windows preview](https://github.com/CyberMist123/light-web-archive/releases/tag/0.2.8)

**Light Web Archive** archives your Xiaohongshu favorites in an Obsidian vault. Browse saved posts, images, videos and comments, search locally, or ask an optional AI provider a question and follow the citations back to your notes. Archiving and keyword search work without an AI key.

Version 0.2.8 includes the model settings, personal Wiki and media updates. Update in place without renaming the plugin folder. Older managed backends are upgraded automatically on first launch. If you run the backend from source or a custom environment, update it to 0.2.8 as well.

## Getting started

The desktop preview targets **Windows x64**. The interface is primarily in Chinese. Try an empty vault first and keep a backup before using bulk actions.

1. Extract the plugin ZIP from the release above. Put the folder containing `main.js` at `.obsidian/plugins/link-brain-actions/` in your vault.
2. Restart Obsidian and enable **Light Web Archive** (listed as **Link Brain Actions** in version 0.2.6) under **Settings → Community plugins**. On first use, setup can download and run uv, Python, the backend and its dependencies from GitHub and Python package sources. Allow several hundred MB for downloads.
3. Open the plugin settings, check the archive location and choose **继续安装** (Continue setup) to finish installing components including the reader. Sign in to the source platform and select **立即同步** (Sync now).

## Permissions and data sharing

- **Files and processes.** The plugin can access files outside the vault and run commands with your user permissions. It uses PowerShell during setup, starts local programs to fetch and index posts, and keeps tools and configuration under `%USERPROFILE%\.link-brain` by default. It lists vault files to locate the catalog and lets you choose additional folders to share.
- **Clipboard and preferences.** Import from clipboard reads text. Copy commands write text or images. Browser local storage remembers layout preferences such as the side panel width.
- **Network and accounts.** Sync contacts Xiaohongshu or, optionally, Bilibili and their media servers. The reader keeps a local login session. Protect your browser profile and plugin settings. API keys saved in the plugin's `data.json` can travel with a vault backup or sync.
- **Optional services.** AI features can send questions, note text, images or audio to your configured providers and may incur charges. Connected MCP clients can read shared content, including folders you select outside the vault. Remote MCP is off by default. Review access before connecting a client.

## 中文快速安装

下载 [Windows 预览版 ZIP](https://github.com/CyberMist123/light-web-archive/releases/download/0.2.8/link-brain-actions-0.2.8.zip)，把解压出的 `link-brain-actions` 文件夹放到测试库的 `.obsidian/plugins/`。重启 Obsidian，在第三方插件里启用。首次启动会联网安装本地后端，进度和后续操作见插件设置。请先用空库试用，避免批量删除。

## License

[MIT + No Capture 1.1 (MITNC-1.1)](LICENSE) © 2026 CyberMist. This is a source-available license. Third-party components retain their respective licenses. Earlier copies released under MIT remain under MIT.
