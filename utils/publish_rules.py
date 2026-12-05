"""Local publish rules used by the catalog and submission checks."""
from math import ceil
from urllib.parse import urlsplit

from uploader.wechat_uploader.constants import (
    WECHAT_ARTICLE_TITLE_MAX, WECHAT_AUTHOR_MAX, WECHAT_DIGEST_MAX, WECHAT_SOURCE_DECLARATIONS,
)
from uploader.zhihu_uploader.constants import (
    ZHIHU_ARTICLE_TITLE_MAX, ZHIHU_VIDEO_TITLE_MIN, ZHIHU_VIDEO_TITLE_MAX, ZHIHU_VIDEO_DESCRIPTION_MAX,
)
from sau_commands.arguments import parse_tags
from utils.video_cover import VIDEO_COVER_FIELDS, video_cover_minimum, video_cover_requirement

TENCENT_SHORT_TITLE_SYMBOLS = "《》“”‘’\"':：+＋?？%％℃"
TENCENT_SHORT_TITLE_RULE = (
    "短标题按 7–15 字填写。支持文字、数字、空格及书名号、引号、冒号、加号、问号、百分号、摄氏度。"
    "中英文逗号统一替换为空格；留空时从作品标题生成。"
)
DOUYIN_NOTE_IMAGE_MAX = 35
KUAISHOU_NOTE_DESCRIPTION_MAX = 500
SHORT_TITLE_REPLACEMENTS = [[",", " "], ["，", " "], ["°C", "℃"], ["°c", "℃"]]

# Bounds mirror the current uploaders. Unverified platform constraints are
# intentionally left to the platform instead of being guessed here.
TEXT_BOUNDS = {
    ("douyin", "upload-video"): {"title": (1, 30)},
    ("douyin", "upload-note"): {"title": (1, 20)},
    ("hupu", "upload-video"): {"title": (4, 40)},
    ("weibo", "upload-video"): {"title": (1, 30)},
    ("zhihu", "upload-video"): {"title": (ZHIHU_VIDEO_TITLE_MIN, ZHIHU_VIDEO_TITLE_MAX), "desc": (0, ZHIHU_VIDEO_DESCRIPTION_MAX)},
    ("zhihu", "upload-article"): {"title": (1, ZHIHU_ARTICLE_TITLE_MAX)},
    ("wechat", "upload-article"): {"title": (1, WECHAT_ARTICLE_TITLE_MAX), "author": (0, WECHAT_AUTHOR_MAX), "digest": (0, WECHAT_DIGEST_MAX)},
    ("dayu", "upload-video"): {"title": (5, 60), "desc": (0, 200)},
    ("dayu", "upload-article"): {"title": (5, 50), "author": (1, 10)},
}

FIELD_LABELS = {
    "account": "发布账号", "title": "标题", "desc": "视频简介", "note": "图文正文", "body": "正文",
    "file": "视频文件", "images": "图文图片", "thumbnail": "视频封面",
    "thumbnail_landscape": "横版封面", "thumbnail_portrait": "竖版封面", "cover": "封面",
    "short_title": "短标题", "author": "作者", "digest": "摘要", "content_file": "长文原稿",
    "notef": "正文文本文件", "category": "分类", "tid": "分区", "source": "信息来源",
    "source_url": "原文链接", "tags": "标签", "topics": "话题", "schedule": "定时发布",
    "declaration": "创作声明", "source_declaration": "内容来源声明", "originality": "原创标识", "claim_original": "声明原创",
    "collection": "合集", "playlist": "播放列表", "headless": "浏览器模式", "debug": "调试模式",
    "visibility": "可见范围", "draft": "保存草稿", "no_broadcast": "不群发", "page": "公共主页",
    "upload_timeout": "上传超时", "result": "结果文件", "theme": "Markdown 主题", "proxy": "代理地址",
    "cover_indices": "正文封面序号", "product_link": "商品链接", "product_title": "商品短标题",
}


def format_tencent_short_title(value: str, *, explicit: bool = False) -> str:
    text = value.replace(",", " ").replace("，", " ").replace("°C", "℃").replace("°c", "℃")
    if explicit and any(not (char.isalnum() or char.isspace() or char in TENCENT_SHORT_TITLE_SYMBOLS) for char in text):
        raise ValueError(f"微信视频号短标题含不支持的符号。{TENCENT_SHORT_TITLE_RULE}")
    filtered = "".join(char for char in text if char.isalnum() or char.isspace() or char in TENCENT_SHORT_TITLE_SYMBOLS)
    title = " ".join(filtered.split())[:15].rstrip()
    return (title + "精彩视频内容分享")[:7] if len(title) < 7 else title


def field_constraints(platform, action, key):
    if action == "upload-video" and key in VIDEO_COVER_FIELDS:
        constraints = {"minimumPixels": video_cover_minimum(kuaishou=platform == "kuaishou")}
        if key == "thumbnail" and platform in {"dayu", "weibo"}:
            constraints["maxBytes"] = 5 * 1024 ** 2
        return constraints
    if (platform, action, key) == ("kuaishou", "upload-note", "note"):
        return {"min": 0, "max": KUAISHOU_NOTE_DESCRIPTION_MAX, "maxWithTags": KUAISHOU_NOTE_DESCRIPTION_MAX}
    if (platform, action, key) == ("douyin", "upload-note", "images"):
        return {"maxItems": DOUYIN_NOTE_IMAGE_MAX}
    if (platform, action, key) == ("tencent", "upload-video", "short_title"):
        return {"symbols": TENCENT_SHORT_TITLE_SYMBOLS, "min": 7, "max": 15, "mode": "characters",
                "replacements": SHORT_TITLE_REPLACEMENTS, "collapseWhitespace": True}
    bounds = TEXT_BOUNDS.get((platform, action), {}).get(key)
    if bounds is None:
        return None
    mode = "characters"
    if platform == "dayu" and key in {"title", "author"}:
        mode = "half-rounded" if action == "upload-article" else "half"
    minimum, maximum = bounds
    return {"min": minimum, "max": maximum, "mode": mode}


def length_rule(constraints):
    minimum, maximum, mode = (constraints[key] for key in ("min", "max", "mode"))
    if mode == "half-rounded":
        suffix = "（单字节字符按半字计，向上取整）"
    elif mode == "half":
        suffix = "（单字节字符按半字计）"
    else:
        suffix = ""
    return (f"{minimum}–{maximum} 字" if minimum else f"最多 {maximum} 字") + suffix + "。"


def field_rule(platform, action, key, kind):
    constraints = field_constraints(platform, action, key)
    if (platform, action, key) == ("tencent", "upload-video", "short_title"):
        return TENCENT_SHORT_TITLE_RULE
    if constraints and "maxWithTags" in constraints:
        return f"描述与话题合计最多 {constraints['maxWithTags']} 字。"
    if constraints and "max" in constraints:
        return length_rule(constraints)
    if action == "upload-video" and key in VIDEO_COVER_FIELDS:
        return video_cover_requirement(kuaishou=platform == "kuaishou") + "。"
    if (platform, action, key) == ("douyin", "upload-note", "images"):
        return f"上传 1–{DOUYIN_NOTE_IMAGE_MAX} 张图片，封面、正文配图和追加图片一起计数。"
    if (platform, action, key) == ("baijiahao", "upload-video", "title"):
        return "编辑器要求 9–30 字。当前发布器会对较短标题补充文字，超长标题截断到 30 字。"
    if (platform, action, key) == ("bilibili", "upload-video", "desc"):
        return "须填写非空的视频简介。"
    if (platform, action, key) == ("bilibili", "upload-article", "category"):
        return "请选择 B 站专栏二级分类，或填写对应的分类 ID。"
    if (platform, action, key) == ("dayu", "upload-video", "file"):
        return "支持本地上传或公开视频直链；必须提供视频封面、分类和信息来源。"
    if platform == "dayu" and key == "source_url":
        return "信息来源为转载时必填 HTTP 或 HTTPS 原文链接；其他来源留空。"
    if platform == "dayu" and key == "cover_indices":
        return "填写 1 个或 3 个互不重复的正文图片序号，从 1 开始。"
    if (platform, action, key) == ("facebook-page", "upload-note", "images"):
        return "图片选填，可从封面、正文插图或追加图片中选取。"
    common = {
        "account": "选择已有登录会话的账号；实际发布账号由所选平台和分组决定。",
        "title": "填写非空标题；平台界面可能另有长度或内容限制。",
        "file": "选择本地视频文件或填写公网 HTTP/HTTPS 视频直链，两者选一。",
        "images": "至少提供一张图片，可从封面、正文插图或追加图片中选取。",
        "content_file": "可提交 HTML、Markdown 或 TXT；图文页也可使用编辑器正文生成原稿。",
        "collection": "选择已存在的合集；批量发布使用本地合集对应的平台名称。",
        "playlist": "填写平台已存在的播放列表名称。",
        "tags": "多个标签用逗号分隔。",
        "author": "填写作品作者名。",
        "digest": "填写文章摘要。",
        "cover": "选择图片作为发布封面。",
        "desc": "填写视频介绍，可包含正文和话题。",
        "note": "填写图文正文，图片从图片字段上传。",
        "notef": "选择本地正文文本文件；命令可用它替换正文输入。",
        "originality": "按实际来源选择原创、转载或不声明，具体选项见下方。",
        "source": "按作品实际来源选择平台要求的标注。",
        "product_link": "填写可用的商品链接。",
        "product_title": "填写商品挂载卡片上的短标题。",
        "claim_original": "工作台按平台配置设置原创状态。仅在作品符合平台原创条件时开启。",
        "declaration": "填写平台编辑器中可选的声明原文。",
    }
    if key in common:
        return common[key]
    return {
        "browser": "选择后台运行或显示浏览器。",
        "checkbox": "勾选启用，留空采用当前命令的默认行为。",
        "file": "选择对应的本地文件，具体格式见字段说明。",
        "number": "填写整数；业务范围以字段说明或平台校验为准。",
        "output": "结果由任务自动生成，可在任务记录下载。",
        "schedule": "填写日期和时间；平台还会校验可预约的时间范围。",
        "select": "从列出的可选值中选择。",
        "text": "填写相应文本；留空时使用默认行为。平台可在发布时进一步校验。",
    }.get(kind, "")


def kuaishou_note_description(note, tags):
    topics = "".join(f"#{tag} " for tag in tags[:3])
    return note + ("\n" if note and topics else "") + topics


def validate_kuaishou_note_description(note, tags):
    text = kuaishou_note_description(note, tags)
    length = len(text.encode("utf-16-le", errors="surrogatepass")) // 2
    if length > KUAISHOU_NOTE_DESCRIPTION_MAX:
        raise ValueError(f"快手图文描述与话题合计最多 {KUAISHOU_NOTE_DESCRIPTION_MAX} 字，当前 {length} 字，请缩短正文或话题")


def validate_publish_fields(platform, action, values):
    if (platform, action) == ("bilibili", "upload-article") and isinstance(values.get("category"), int):
        if values["category"] <= 0:
            raise ValueError("请输入有效的 B 站专栏分类 ID")
    if (platform, action) == ("kuaishou", "upload-note"):
        validate_kuaishou_note_description(values.get("note") or "", parse_tags(values.get("tags")))

    for key, bounds in TEXT_BOUNDS.get((platform, action), {}).items():
        value = values.get(key)
        if not isinstance(value, str):
            continue
        minimum, maximum = bounds
        mode = field_constraints(platform, action, key)["mode"]
        value = value.strip() if key == "title" or mode != "characters" else value
        if mode == "characters":
            length = len(value)
        else:
            length = sum(.5 if ord(char) <= 255 else 1 for char in value)
            if mode == "half-rounded":
                length = ceil(length)
        if not minimum <= length <= maximum:
            raise ValueError(f"{FIELD_LABELS[key]}需满足：{length_rule(field_constraints(platform, action, key))} 当前 {length:g} 字")

    if (platform, action) == ("wechat", "upload-article"):
        if not values.get("prepare_only") and not values.get("cover"):
            raise ValueError("微信公众号发表必须提供封面")
        if "source_declaration" in values and values["source_declaration"] not in WECHAT_SOURCE_DECLARATIONS:
            raise ValueError("请选择有效的微信公众号内容来源声明")
    if (platform, action) == ("douyin", "upload-note") and len(values.get("images") or []) > DOUYIN_NOTE_IMAGE_MAX:
        raise ValueError(f"图文最多上传 {DOUYIN_NOTE_IMAGE_MAX} 张图片")
    if (platform, action) == ("bilibili", "upload-video") and not (values.get("desc") or "").strip():
        raise ValueError("视频简介为必填项")

    if (platform, action) == ("tencent", "upload-video"):
        short_title = values.get("short_title")
        if short_title:
            format_tencent_short_title(short_title, explicit=True)
    if platform == "dayu" and action in {"upload-video", "upload-article"}:
        source_url = values.get("source_url") or ""
        if values.get("source") == "转载":
            parsed = urlsplit(source_url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("信息来源为转载时，须提供 HTTP 或 HTTPS 原文链接")
        elif source_url:
            raise ValueError("仅信息来源为转载时可以填写原文链接")
        indices = values.get("cover_indices") or []
        if indices and (len(indices) not in {1, 3} or len(set(indices)) != len(indices) or min(indices) < 1):
            raise ValueError("正文封面序号须为 1 个或 3 个互不重复的正整数")


def effective_field_constraints(platform, action, key, rule):
    constraints = dict(field_constraints(platform, action, key) or {})
    if rule.get("min") is not None:
        constraints["min"] = max(rule["min"], constraints.get("min", 0))
    if rule.get("max") is not None:
        constraints["max"] = min(rule["max"], constraints.get("max", rule["max"]))
    if rule.get("replacements"):
        constraints["replacements"] = rule["replacements"] + constraints.get("replacements", [])
    return constraints or None


def prepare_publish_fields(platform, action, values, rules):
    """Apply literal replacements once, then validate the value sent to the platform."""
    result = values.copy()
    keys = set(rules)
    if (platform, action) == ("tencent", "upload-video"):
        keys.add("short_title")
    for key in sorted(keys):
        value = result.get(key)
        if not isinstance(value, str) or not value:
            continue
        constraint = effective_field_constraints(platform, action, key, rules.get(key, {})) or {}
        for source, replacement in constraint.get("replacements", []):
            value = value.replace(source, replacement)
        if constraint.get("collapseWhitespace"):
            value = " ".join(value.split())
        mode = constraint.get("mode", "characters")
        measured = value.strip() if key == "title" or mode != "characters" else value
        length = len(measured)
        if mode != "characters":
            length = sum(.5 if ord(char) <= 255 else 1 for char in measured)
            if mode == "half-rounded":
                length = ceil(length)
        label = FIELD_LABELS.get(key, key)
        minimum, maximum = constraint.get("min"), constraint.get("max")
        if minimum is not None and length < minimum:
            raise ValueError(f"{label}最少 {minimum} 字，替换后当前 {length:g} 字")
        if maximum is not None and length > maximum:
            raise ValueError(f"{label}最多 {maximum} 字，替换后当前 {length:g} 字")
        result[key] = value
    validate_publish_fields(platform, action, result)
    return result
