"""Fixed choices for platform preferences and their video CLI values."""

from uploader.zhihu_uploader.constants import ZHIHU_VIDEO_MARKS
from uploader.wechat_uploader.constants import WECHAT_DEFAULT_SOURCE_DECLARATION, WECHAT_SOURCE_DECLARATIONS

NONE = "none"
ORIGINALITY = ("yes", "no")
DOWNLOAD = ("yes", "no")
KUAISHOU_DECLARATIONS = (
    "内容为AI生成",
    "演绎情节，仅供娱乐",
    "个人观点，仅供参考",
    "素材来源于网络",
)
DOUYIN_DECLARATIONS = ("内容由AI生成", "内容为转载信息", "内容为个人观点或见解")
AI_DECLARATIONS = {
    "kuaishou": KUAISHOU_DECLARATIONS[0],
    "douyin": DOUYIN_DECLARATIONS[0],
    "tencent": "含AI生成内容",
    "zhihu": "含 AI 生成内容",
    "alipay": "内容由AI生成",
}

FIELDS = {
    "enabled": ("启用", "yes"),
    "login_identity_verification": ("登录实名认证", "no"),
    "allow_download": ("允许下载", "no"),
    "originality": ("原创标识", "yes"),
    "author_declaration": ("作者声明", NONE),
    "multi_device_online": ("允许多端在线", NONE),
    "cover_aspect_ratio": ("封面宽高比", "2.35:1"),
    "source_declaration": ("内容来源声明", WECHAT_DEFAULT_SOURCE_DECLARATION),
    "admin_confirmation": ("发布确认", "no"),
}
MULTI_DEVICE_DEFAULTS = {"tencent": "no", "wechat": "yes", "kuaishou": "yes"}
ENUMS = {
    "wechat": {"cover_aspect_ratio": ("2.35:1",), "source_declaration": WECHAT_SOURCE_DECLARATIONS},
    "kuaishou": {"allow_download": DOWNLOAD, "author_declaration": KUAISHOU_DECLARATIONS},
    "douyin": {"allow_download": DOWNLOAD, "author_declaration": DOUYIN_DECLARATIONS},
    "tencent": {"originality": ORIGINALITY, "author_declaration": (AI_DECLARATIONS["tencent"],)},
    "zhihu": {"originality": ORIGINALITY, "author_declaration": ZHIHU_VIDEO_MARKS},
    "alipay": {"author_declaration": (AI_DECLARATIONS["alipay"],)},
}
LABELS = {NONE: "无", "yes": "是", "no": "否"}
MANAGED_ARGUMENTS = {
    "allow_download", "claim_original", "originality_state", "originality",
    "author_declaration", "declaration", "video_mark",
}


def field_options(platform, field):
    if field in {"enabled", "login_identity_verification", "admin_confirmation"}:
        return ("yes", "no")
    if field == "source_declaration" and platform == "wechat":
        return WECHAT_SOURCE_DECLARATIONS
    if field == "multi_device_online":
        return (NONE, "yes", "no")
    return (NONE, *ENUMS.get(platform, {}).get(field, ()))


def platform_defaults(platform):
    defaults = {
        field: default if default in field_options(platform, field) else NONE
        for field, (_, default) in FIELDS.items()
    }
    defaults["multi_device_online"] = MULTI_DEVICE_DEFAULTS.get(platform, NONE)
    if platform == "wechat":
        defaults["admin_confirmation"] = "yes"
    return defaults


def apply_video_overrides(platform_preferences, overrides):
    if (not isinstance(overrides, dict)
            or overrides.keys() - {"allow_download", "originality", "ai_generated"}
            or any(value not in ("default", "yes", "no") for value in overrides.values())):
        raise ValueError("视频发布选项无效")
    effective = {}
    for platform, defaults in platform_preferences.items():
        values = defaults.copy()
        for field in ("allow_download", "originality"):
            selected = overrides.get(field)
            if defaults[field] != NONE and selected in field_options(platform, field):
                values[field] = selected
        ai_label = AI_DECLARATIONS.get(platform)
        ai_setting = overrides.get("ai_generated")
        if ai_label and ai_setting == "yes":
            values["author_declaration"] = ai_label
        elif ai_setting == "no" and values["author_declaration"] == ai_label:
            values["author_declaration"] = NONE
        effective[platform] = values
    return effective


def publish_arguments(platform, values):
    argv = []
    download = values["allow_download"]
    original = values["originality"]
    declaration = values["author_declaration"]
    if download != NONE:
        argv.append(f"--allow-download={download}")
    if platform == "tencent" and original != NONE:
        argv.append(f"--originality-state={original}")
    if platform == "zhihu":
        argv.append("--originality=" + {"yes": "original", "no": "reprint", NONE: NONE}[original])
        argv.append(f"--video-mark={declaration}")
    if platform in {"tencent", "alipay"} or platform == "kuaishou" and declaration != NONE:
        argv.append(f"--author-declaration={declaration}")
    if platform == "douyin" and declaration != NONE:
        argv.append(f"--declaration={declaration}")
    return argv
