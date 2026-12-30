"""给 AI 的权限：键、默认值、给人看的名字。和插件 mcp-modes.js 是同一份（tests/test_ai_modes.py 会核对）。只放数据，不引用别的模块。"""

# 收藏、批注、Wiki 都是私人内容（1230 作者）：1230 起新加的一律默认关，只读的也关，让用户自己打开；升级不改老功能
MCP_DEFAULTS = dict.fromkeys(("search", "ask", "read", "image", "files", "recent", "history",
                             "index", "pwiki", "guide", "skills",
                             "topics_read", "topics_edit", "selections_read", "selections_edit"), True)
MCP_DEFAULTS.update(dict.fromkeys(("wiki", "annotations", "browse", "whats_new", "timeline", "frame",
                                  "comment", "danmaku", "mention", "delete_annotation", "frame_describe",
                                  "transcribe", "cowatch", "catch"), False))
# 给人看的名字，和设置页同一份（网页授权页列「现在让 AI 用的」）
FEATURE_NAMES = {
    "search": "搜收藏", "read": "读收藏", "image": "看原图", "recent": "看近期收藏",
    "index": "看分类索引", "topics_read": "看星标主题", "selections_read": "看选集", "guide": "读功能说明",
    "skills": "读回答模板", "timeline": "看视频时间轴", "frame": "看视频画面", "browse": "随便翻一篇",
    "annotations": "看批注", "whats_new": "有什么新的", "comment": "留评论", "danmaku": "发弹幕",
    "mention": "看和回复 @", "delete_annotation": "删自己的批注", "pwiki": "看个人 Wiki", "wiki": "看分类 Wiki",
    "files": "读开放文件夹", "history": "看搜索记录", "topics_edit": "改星标主题", "selections_edit": "保存选集",
    "ask": "用插件的问答模型", "frame_describe": "用插件的识图模型", "transcribe": "把视频里的话转成文字", "cowatch": "做共看稿",
    "catch": "帮你收链接",
}
# 「查资料」：新装默认的那一套（和插件 mcp-modes.js 的 LOOKUP 一致）
LOOKUP = ("search", "read", "image", "recent", "index", "topics_read", "selections_read", "guide", "skills")
