"""Fixed choices for video platform preferences and their CLI values."""

from uploader.zhihu_uploader.constants import ZHIHU_VIDEO_MARKS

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

FIELDS = {
    "allow_download": ("允许下载", "no"),
    "originality": ("是否原创", "yes"),
    "author_declaration": ("作者声明", NONE),
}
ENUMS = {
    "kuaishou": {"allow_download": DOWNLOAD, "author_declaration": KUAISHOU_DECLARATIONS},
    "douyin": {"allow_download": DOWNLOAD, "author_declaration": DOUYIN_DECLARATIONS},
    "tencent": {"originality": ORIGINALITY, "author_declaration": ("含AI生成内容",)},
    "zhihu": {"originality": ORIGINALITY, "author_declaration": ZHIHU_VIDEO_MARKS},
    "alipay": {"author_declaration": ("内容由AI生成",)},
}
LABELS = {NONE: "无", "yes": "是", "no": "否"}
MANAGED_ARGUMENTS = {
    "allow_download", "claim_original", "originality_state", "originality",
    "author_declaration", "declaration", "video_mark",
}


def field_options(platform, field):
    return (NONE, *ENUMS.get(platform, {}).get(field, ()))


def platform_defaults(platform):
    return {
        field: default if default in field_options(platform, field) else NONE
        for field, (_, default) in FIELDS.items()
    }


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
