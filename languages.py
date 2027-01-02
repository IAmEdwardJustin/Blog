"""Bilingual UI strings. Translation is applied to templates before user data is inserted."""
from contextvars import ContextVar
from contextlib import contextmanager
import re

_ENGLISH = ContextVar("english", default=False)


@contextmanager
def language(english):
    token = _ENGLISH.set(english)
    try:
        yield
    finally:
        _ENGLISH.reset(token)


def en():
    return _ENGLISH.get()


def ui(zh, english):
    return english if en() else zh


BIO = "Hi, I’m Edward. I live in Chengdu, where reason and romance share the same desk."

STRINGS = {
    "跳到正文": "Skip to content", "首页": "Home", "主导航": "Main navigation",
    "文章": "Writing", "栏目": "Collections", "关于": "About",
    "切换深浅色主题": "Toggle theme", "打开导航": "Open menu",
    "写给未来某天<br>愿意重读的自己。": "For the day I come back<br>to read these pages.",
    "全部文章": "All posts", "关于这本笔记": "About this journal",
    "原生 HTML / CSS / JS": "Plain HTML / CSS / JS", "Python 静态生成": "Built with Python",
    "无框架，无追踪": "No frameworks or tracking",
    "由 {{AUTHOR}} 在<br>某个安静的夜里手写。": "Handwritten by {{AUTHOR}}<br>one quiet evening.",
    "回到顶部": "Back to top",
    "慢一点，<br>把生活写成<em>诗。</em>": "Slow down.<br>Write life into<br><em>poetry.</em>",
    "浏览文章": "Browse posts", "关于我": "About me",
    "写作不是为了被看见，<br>而是为了在纷乱里，<br>认出自己真正相信的东西。": "I write to hear<br>what I believe<br>through the noise.",
    "你好，我是 Edward，现居成都，大概是个习惯把理性与浪漫摆在同一张书桌上的人。": BIO,
    "白天常和数学证明、代码折腾在一起，喜欢用尽量克制的工具解决具体问题——这个零框架、无广告的小站就是这么搭起来的；闲下来的时候，多半在琴键前重新打磨基本功、沉迷李斯特与肖邦的浪漫主义织体，偶尔也试着自己写几段曲子。":
        "I spend much of the day working through proofs and tinkering with code. I like solving concrete problems with simple tools. That’s how I built this little site, with no frameworks and no ads. In my spare time I’m usually at the piano, revisiting the basics, getting lost in the rich textures of Liszt and Chopin, or trying my hand at a few bars of my own.",
    "除此之外，我还爱带着胶片机和单反出门，在光影、药水与颗粒感里留住转瞬即逝的日常，也喜欢读点旧书、写点随笔。":
        "I also take my film camera and DSLR out for walks. Light and shadow, darkroom chemicals and grain help me hold on to fleeting moments. I like reading old books and writing the occasional essay, too.",
    "这里是一块没有算法推荐的自留地，用来安放我的笔记、影像、音乐习作和还没想清楚的念头——慢一点写，也欢迎你慢一点读。":
        "This is my corner of the web, free of recommendation algorithms. It’s a home for my notes, photographs, musical sketches and thoughts I’m still working out. I take my time writing here. I hope you’ll take yours reading.",
    "分钟阅读": "min read", "写于某个普通的日子": "A note from Chengdu",
    "谢谢你读到这里。": "Thank you for reading.",
    "留言": "Comments", "评论保存在 Cloudflare D1 数据库。": "Comments are stored in Cloudflare D1.",
    "正在翻找留言…": "Loading comments…", "写一条留言": "Leave a comment",
    "无需登录 · 以文字相认": "No sign-in required", "你的名字": "Name",
    "怎么称呼你？": "What should we call you?", "网站": "Website",
    "想说的话": "Comment", "留一点回声…": "Share your thoughts…", "发表留言": "Post comment",
    "留言会公开显示，请勿填写敏感个人信息。删除凭证只保存在你自己的浏览器里。":
        "Comments are public. Please keep private details to yourself. Only this browser stores your deletion token.",
    "切换栏目": "Browse collections", "文章排序": "Sort posts", "最新发布": "Newest",
    "最早发布": "Oldest", "字数最多": "Longest", "卡片视图": "Card view", "列表视图": "List view",
    "按标签筛选": "Filter by tag", "搜索文章": "Search posts",
    "搜索栏目、标题、标签或正文…": "Search titles, tags and text…",
    "篇文章": "posts", "篇 ·": "posts ·", " 字": " words", "清除筛选": "Clear filters",
    "没有找到相符的篇章": "No matching posts", "换一个关键词，或清除标签筛选再试试。": "Try another keyword or clear the selected tag.",
    "重置筛选": "Reset filters", "栏目总览": "All collections",
    "这一页，漂去了别的海域。": "This page has drifted away.",
    "你访问的地址不存在，或者这篇文章已经被重新安放。": "This page may have moved or no longer exists.",
    "回到首页": "Back home", "最近文章": "Recent posts", "搜索": "Search",
    "搜索文章、标签或栏目": "Search posts, tags or collections",
    "书房": "Study",
}
PATTERN = re.compile("|".join(map(re.escape, sorted(STRINGS, key=len, reverse=True))))


def template(text):
    if not en():
        return text
    return PATTERN.sub(lambda m: STRINGS[m.group()], text)


TAGS = {"阅读":"Reading","生活":"Life","工程":"Engineering","关于本站":"Site notes",
        "随笔":"Essays","专注":"Focus","设计":"Design","前端":"Front end",
        "市场跟踪":"Market watch","示例":"Sample"}
SUBTITLES = {
    "math": "Problems, proofs and olympiads",
    "music": "At the piano and on the page",
    "photography": "Film, digital and city light",
    "code": "Building useful tools",
    "economics": "Markets, policy and capital",
    "commentary": "Perspectives on current affairs",
    "essays": "Books, life and reflections",
}
