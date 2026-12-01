# Web 发布工作台

Web 工作台与 `sau` CLI 共用平台、参数、会话文件和执行逻辑。支持 CLI 已注册的视频、图文、文章、核验和删除操作，以及独立的文章渲染工具。平台和操作不同，表单提供的选项也不同。TikTok 仍使用仓库里的独立上传器。

## 启动

准备 Python 3.10–3.12 和 Node.js 22。首次配置需从 `conf.example.py` 复制出 `conf.py`，然后在项目根目录执行：

```bash
uv sync --extra web
uv run patchright install chromium
npm --prefix sau_frontend install
npm --prefix sau_frontend run build
uv run python sau_backend.py
```

打开 <http://127.0.0.1:5409> 进入工作台。开发前端时保留后端进程，并运行 `npm --prefix sau_frontend run dev`。工作台面向本机单用户使用，扫码和其他人工操作都在运行后端的电脑上完成。

Docker 可以用 `docker build -t sau-web .` 构建。运行时用
`docker run --rm -p 127.0.0.1:5409:5409 -v sau-cookies:/app/cookies sau-web`
将工作台映射到本机，并保留账号会话。需要可见浏览器完成扫码的平台，使用上面的本机启动方式。

## Linux 服务器启动

安装上面的依赖并配置 `conf.py` 后，在项目根目录运行：

```bash
./start_backend.sh
./start_frontend.sh
```

脚本也接受 `status` 和 `stop`。日志在 `logs/backend.log` 和 `logs/frontend.log`。
两个服务仅监听服务器的回环地址。可以从自己的电脑通过 SSH 转发前端端口：

```bash
ssh -N -L 5173:127.0.0.1:5173 用户名@服务器
```

保持 SSH 会话打开，在自己的电脑访问 <http://127.0.0.1:5173>。需要扫码的浏览器仍在服务器上运行，需要服务器有可用的图形会话。

需要清理卡住的自动化浏览器时，先运行 `./stop_browsers.sh --dry-run` 查看进程，再运行
`./stop_browsers.sh`。它会停止服务器上的 Playwright / Patchright 浏览器，正在使用这些浏览器的任务也会中断。如果进程仍处于 `D` 状态，脚本会列出剩余 PID。

## 使用

1. 先选择平台和「登录 / 更新会话」，填写账号别名并在打开的浏览器窗口完成登录。已有 CLI 会话可直接按别名选用。哔哩哔哩登录需要交互式终端，运行 `sau bilibili login --account 账号别名` 后即可回到 Web 检查并发布。
2. 选择发布操作，填写该平台的必填参数。正文配图可用相对路径，并通过「正文配图目录」上传对应目录。渲染 Markdown 前先在「文章工具」安装渲染依赖。
3. 提交后查看任务日志、命令退出状态和可用的结果文件。工作台一次运行一项任务，最近 12 项任务随服务进程保留，重启前可下载所需结果。

支持仅准备、草稿、查询选项或定时发布的平台会显示相应选项。抖音和快手的 CLI 发布命令会提交发布或定时发布。命令完成后可在日志中查看平台返回的提交、草稿或核验状态。

## 使用旧版数据

新版工作台无需初始化旧版数据库。已有的 `db/database.db`、`cookiesFile/`、`videoFile/` 可以继续保留：

- 在抖音、快手、视频号或小红书的账号栏选择「迁移会话」，将兼容的旧会话复制到 `cookies/`。如果旧会话过期或格式不兼容，重新登录即可。
- 视频发布表单可直接选择旧素材库里仍存在的文件。侧栏的旧版入口保留旧数据界面。旧版扫码和会话检查还需要旧版 Playwright、`xhs` 依赖及相应浏览器。

平台安装和操作细节见 [CLI 使用指南](./CLI.md)。
