"""Size validation shared by video upload entry points."""
from pathlib import Path


VIDEO_COVER_FIELDS = frozenset({"thumbnail", "thumbnail_landscape", "thumbnail_portrait"})


def video_cover_minimum(*, kuaishou=False):
    return 401 if kuaishou else 400


def video_cover_requirement(*, kuaishou=False):
    if kuaishou:
        return f"快手封面宽和高都必须大于 {video_cover_minimum(kuaishou=True) - 1} px"
    return f"视频封面宽和高都不能低于 {video_cover_minimum()} px"


def validate_video_cover(file_path: str | Path, *, kuaishou: bool = False) -> Path:
    from cv2 import IMREAD_UNCHANGED, imdecode
    from numpy import frombuffer, uint8

    path = Path(file_path)
    data = path.read_bytes()
    image = imdecode(frombuffer(data, dtype=uint8), IMREAD_UNCHANGED) if data else None
    if image is None:
        raise ValueError("无法读取视频封面图片，请更换有效图片")

    height, width = image.shape[:2]
    minimum = video_cover_minimum(kuaishou=kuaishou)
    if width < minimum or height < minimum:
        requirement = video_cover_requirement(kuaishou=kuaishou)
        raise ValueError(f"{requirement}，当前为 {width} × {height} px")
    return path
