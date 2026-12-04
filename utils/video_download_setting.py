"""Set a creator form's download permission through a labeled binary control."""

from patchright.async_api import expect


async def set_video_download(page, value, logger):
    if value is None:
        return
    labels = {
        "允许下载": True,
        "允许下载此作品": True,
        "允许他人下载": True,
        "允许他人下载视频": True,
        "允许他人下载作品": True,
        "允许他人保存视频": True,
        "不允许下载": False,
        "不允许下载此作品": False,
        "不允许他人保存视频": False,
        "禁止下载": False,
    }
    for label, positive in labels.items():
        for role in ("checkbox", "switch"):
            control = page.get_by_role(role, name=label, exact=True).filter(visible=True)
            if await control.count() != 1:
                continue
            checked = (value == "yes") == positive
            if await control.is_checked() != checked:
                await control.click(timeout=5000)
            await expect(control).to_be_checked(checked=checked)
            logger.success(f"允许下载：{'是' if value == 'yes' else '否'}")
            return
    raise RuntimeError("发布页未找到可确认的下载权限开关，已停止发布。若此账号没有该选项，请在平台配置中选择「无」。")
