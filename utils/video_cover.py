"""Size validation shared by video upload entry points."""
from pathlib import Path


VIDEO_COVER_FIELDS = frozenset({"thumbnail", "thumbnail_landscape", "thumbnail_portrait"})


def validate_video_cover(file_path: str | Path, *, kuaishou: bool = False) -> Path:
    from cv2 import IMREAD_UNCHANGED, imdecode
    from numpy import frombuffer, uint8

    path = Path(file_path)
    data = path.read_bytes()
    image = imdecode(frombuffer(data, dtype=uint8), IMREAD_UNCHANGED) if data else None
    if image is None:
        raise ValueError("无法读取视频封面图片，请更换有效图片")

    height, width = image.shape[:2]
    minimum = 401 if kuaishou else 400
    if width < minimum or height < minimum:
        requirement = "快手封面宽和高都必须大于 400 px" if kuaishou else "视频封面宽和高都不能低于 400 px"
        raise ValueError(f"{requirement}，当前为 {width} × {height} px")
    return path
