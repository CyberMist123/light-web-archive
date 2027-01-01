# Light Web Archive

**Automatic Xiaohongshu (RedNote) and Bilibili favorites sync, AI-ready Markdown conversion, full-text search, and MCP co-reading.**

Save posts on your phone as usual. LWA downloads the text, images, videos, comments and attachments into your local Obsidian vault on a schedule, including older favorites in batches. Text in images, speech in videos, and attached documents are converted into structured, AI-ready Markdown files you can search locally or reuse anywhere.

Archiving, browsing and basic search work without an AI API key or manual tagging. Connect the AI assistants you already use, including Claude Code, Codex and ChatGPT, through MCP—and optionally let them reply to your local notes and leave signed timed comments (danmaku) while watching videos together.

小红书、B 站收藏自动同步与本地归档，图文、视频和附件全转 AI 机读版 Markdown，支持 Obsidian 浏览、MCP 检索以及 @AI 回批注与发视频弹幕。

[中文介绍](README.zh-CN.md) · [Install](#install) · [Guide](docs/GUIDE.en.md) · [Download 0.2.9](https://github.com/CyberMist123/light-web-archive/releases/tag/0.2.9)

Windows 10 / 11 (x64) preview · Interface primarily in Chinese · Bilibili sync is optional

![LWA gallery with Xiaohongshu posts and Bilibili videos](docs/images/catalog.png)

## Save the content, not just the links

Set a schedule and your PC can sync favorites even with Obsidian closed. Saved content remains accessible offline if the original post is removed.

| | Xiaohongshu (RedNote) | Bilibili (optional) |
| --- | --- | --- |
| Sources | Favorites, including private favorites | Favorite folders, Watch Later |
| Content and media | Post text, original images, videos, attachments such as PDF and Word | Local videos, covers, original metadata, multi-part videos |
| Comments and subtitles | Comments, nested replies, comment images and voice comments | Available subtitles and original timed comments (danmaku) |

Xiaohongshu comments are collected in batches: 20 top-level comments by default, with replies fetched in later runs.

The [Chrome extension](extensions/lwa-xhs-collector/README.md) lets you save an individual post as you browse. Click ↓ to queue a Xiaohongshu post or download a Bilibili video to your PC. Share-link import is also supported. Posts can be archived first if an attachment, image recognition or transcription step fails, with processing retried later.

## Search inside images, videos and documents

Remember half a sentence from a screenshot or a word spoken in a video? Use it to find the original post.

- **Images:** local OCR extracts text from images and comment images.
- **Videos:** offline speech-to-text and OCR of on-screen text, including videos without speech.
- **Attachments:** convert PDF and Word to Markdown; scanned PDFs or broken text layers can use OCR.
- **Comments:** search fetched comments and nested replies alongside the post.

These processing steps and basic keyword search run locally, free of charge and without an AI API key. Optional vision models can convert tables in images into Markdown tables and flowcharts into Mermaid diagrams. AI summaries help assistants select relevant material, while vector indexes enable semantic search.

Each saved post has three corresponding versions:

| Original files | Visual reading view | AI-readable Markdown |
| --- | --- | --- |
| Original images, videos, attachments and raw data | Post page, video player, comments and danmaku | Text, OCR, transcripts, comment and image references, attachment text |

**Humans read the original visual layout; AIs read structured Markdown.** The Markdown is a standalone file you can read, copy, export or use with another tool. The original files remain available for reprocessing and rendering.

## Browse your own collection like the original apps

- **Gallery:** Xiaohongshu posts and Bilibili videos appear together. Open 今日新增 (New today) to see recent imports.
- **Stars:** mark posts with ★ and find them later under 已收藏 (Starred).
- **Post view:** images next to the text, with an image carousel and comments.
- **Local video:** hover over a Bilibili thumbnail for a muted preview, then play the video with its original danmaku.
- **Annotations:** add a note under a post or a timed comment to a video. Your additions stay on your PC.

Your own annotations are also searchable locally.

## Let your AI assistant search your favorites

Connect clients such as Claude Code, Codex, Gemini CLI, Cursor and Claude Desktop via MCP. With remote access configured, compatible web clients such as ChatGPT and claude.ai can also access the material you authorize.

While you are working through an engineering problem, your AI assistant can find related projects, papers or tutorials you saved months ago and bring useful details from the post or its comments into the discussion. Clients with proactive tool calling can search as part of an ongoing conversation.

You can also ask directly:

> Which multi-agent scheduling approaches have I saved? Compare their implementations, with project links, original posts and evidence from the comments.

An assistant can read the Markdown, check original images, inspect a comment thread, and look at video frames and timestamps. You can authorize additional local folders, so your notes and engineering documents can be used alongside your favorites.

Your library stays available when you switch AI assistants.

### Share Markdown files without MCP

Select several posts and choose 复制文件包 (Copy bundle) to paste the files into an app that accepts attachments, or 导出资料包 (Export bundle) to save them as Markdown files. With MCP, you can also save a named selection and ask your assistant to read it later.

## Read and watch together

Leave an annotation, @ a connected assistant, or ask a question at a specific point in a video. With the co-reading mode and appropriate permissions enabled, the assistant can find your annotation, check the original images, subtitles, frames and comments, then reply locally or leave a timed comment (danmaku) on the video.

Different assistants can sign with their own names. Added comments, replies and danmaku stay on your PC and are never posted back to the original platforms.

## Free and optional features

| No model API key required in LWA | Optional model features |
| --- | --- |
| Sync, local archive, browsing | AI summaries and vision-based OCR correction |
| Keyword search, local OCR | Tables from images to Markdown, flowcharts to Mermaid |
| Offline transcription, PDF / Word to Markdown | Vector search, built-in Q&A |
| Basic MCP search, reading and local annotations | AI-generated video viewing notes |

Some local features require additional components. Connected AI assistants use your own accounts and quotas.

## Install

1. Find **Light Web Archive** in Obsidian Community Plugins, or download the [0.2.9 plugin ZIP](https://github.com/CyberMist123/light-web-archive/releases/download/0.2.9/link-brain-actions-0.2.9.zip) and place the extracted `link-brain-actions` folder in your vault's `.obsidian/plugins/`.
2. Enable Light Web Archive under Settings → Community plugins. The first run downloads the local backend and dependencies.
3. Follow the setup prompts, install the reader component, sign in by QR code and choose 立即同步 (Sync now).
4. Set a sync schedule in the plugin settings. Enable Bilibili sync separately if desired.

Try a new, empty vault first. See the [installation and troubleshooting guide](docs/WINDOWS-BETA-CHECKLIST.md).

To connect an AI, open CLI 与外接 MCP in the plugin settings and select your client. Web clients require an HTTPS setup and authorization. See [remote MCP access](docs/remote-access.md).

### Before you start

- Syncing uses your own platform login. LWA slows requests and pauses on verification or login errors. Platform restrictions are still possible.
- The default limit is 50 newly imported posts per day. Older favorites and comment replies arrive in batches; gaps are recorded in the archive.
- The plugin runs local programs with your user permissions. Data is stored locally by default; material shared with an AI may be sent to its provider. Remote MCP is off by default, and write access requires authorization. Keep credentials in plugin settings private when backing up a vault. See [permissions and data sharing](docs/GUIDE.en.md#permissions-and-data-sharing).

## Documentation

[English guide](docs/GUIDE.en.md) · [中文完整手册](docs/GUIDE.zh-CN.md) · [Troubleshooting](docs/WINDOWS-BETA-CHECKLIST.md) · [Remote MCP](docs/remote-access.md) · [Changelog](CHANGELOG.md)

[MIT + No Capture 1.1](LICENSE), source-available. © 2026 CyberMist
