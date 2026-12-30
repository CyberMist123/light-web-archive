// AI 能做什么：29 项权限、六个使用场景、两种用法。设置页（settings-v6.js）和首次安装（main.src.js）共用这一份。
// 键 · 名字 · 说明 · 默认 · 场景。收藏、批注、Wiki 都是私人内容：以后新加的一律默认关；键、名字和默认值要和 link_brain/mcp_modes.py 一致。
// 这里的「默认」只给升级上来、从没选过的老用户用（保持他原来能用的）；新装的直接是「查资料」。
'use strict';
const MCP_FEATURES = [
  ['search', '搜收藏', '按关键词找，搜过的词会记在本机。', true, 'find'],
  ['read', '读收藏', '读全文和附件。', true, 'find'],
  ['image', '看原图', '看归档里的图片。', true, 'find'],
  ['recent', '看近期收藏', '最近收了哪些。', true, 'find'],
  ['index', '看分类索引', '按分类翻。', true, 'find'],
  ['topics_read', '看星标主题', '主题和里面的篇目。', true, 'find'],
  ['selections_read', '看选集', '你存过的选集。', true, 'find'],
  ['guide', '读功能说明', '让 AI 知道这些功能怎么用。', true, 'find'],
  ['skills', '读回答模板', '让 AI 按菜谱、攻略这类格式回答。', true, 'find'],
  ['timeline', '看视频时间轴', '第几秒有什么字幕、画面文字和弹幕。', false, 'video'],
  ['frame', '看视频画面', '用这台电脑从视频里截图给 AI 看，不另外花钱。', false, 'video'],
  ['browse', '随便翻一篇', '优先翻你留过言的。', false, 'talk'],
  ['annotations', '看批注', '读收藏时带上你的批注，搜索也会带出批注里的句子。', false, 'talk'],
  ['whats_new', '有什么新的', '本机记下它读过哪些。开了看批注，还会列出你新写的。', false, 'talk'],
  ['comment', '留评论', '只写在本机收藏里，不发回原平台。', false, 'talk'],
  ['danmaku', '发弹幕', '只在本机的视频上飘，不发到 B 站。', false, 'talk'],
  ['mention', '看和回复 @', '写给它的 @，就算没开看批注它也看得到。', false, 'talk'],
  ['delete_annotation', '删自己的批注', '只能删它自己写的。', false, 'talk'],
  ['pwiki', '看个人 Wiki', '里面可能有日记，搜索也能找到。', true, 'private'],
  ['wiki', '看分类 Wiki', '读已生成的分类整理页。', false, 'private'],
  ['files', '读开放文件夹', '搜索和阅读你开放的其他文件夹。', true, 'private'],
  ['history', '看搜索记录', '以前搜过什么词，都看得到。', true, 'private'],
  ['topics_edit', '改星标主题', '可删除主题。没填关键词时可能调用收费模型。', true, 'tidy'],
  ['selections_edit', '保存选集', '可覆盖原来的选集。', true, 'tidy'],
  ['ask', '用插件的问答模型', '把问题和相关收藏交给它回答，可能收费。AI 自己查、自己答不用开这个。', true, 'cost'],
  ['frame_describe', '用插件的识图模型', '把视频截图交给它描述，可能收费。AI 自己能看图就不用开。', false, 'cost'],
  ['transcribe', '把视频里的话转成文字', '在后台跑，用收费服务时按量计费。', false, 'cost'],
  ['cowatch', '做共看稿', '把视频画面和声音写成按秒走的稿子，用本机 Antigravity 的额度。打开后每晚还会自动做最多 3 个。', false, 'cost'],
  ['catch', '帮你收链接', '联网保存一条链接，识图可能收费。', false, 'cost'],
];
const MCP_SCENES = [
  ['find', '找收藏', '搜、读全文和附件、看图，翻分类和选集'],
  ['video', '看视频', '看每一秒的字幕，截一帧画面'],
  ['talk', '一起聊', '看你的批注和新留言，在本机留评论、发弹幕、回复 @'],
  ['private', '更私人的', '个人 Wiki（可能有日记）、其他文件夹、搜索记录'],
  ['tidy', '改我的整理', '改或删星标主题，覆盖选集'],
  ['cost', '花钱或占电脑', '用插件的模型、转文字、做共看稿、联网收链接'],
];
const MCP_KEYS = MCP_FEATURES.map(f => f[0]);
const inScenes = (...ids) => MCP_FEATURES.filter(f => ids.includes(f[4])).map(f => f[0]);
const LOOKUP = inScenes('find'), TOGETHER = inScenes('find', 'video', 'talk');
module.exports = { MCP_FEATURES, MCP_SCENES, MCP_KEYS, LOOKUP, TOGETHER, inScenes, mcpFlags: keys => Object.fromEntries(MCP_KEYS.map(k => [k, keys.includes(k)])) };
