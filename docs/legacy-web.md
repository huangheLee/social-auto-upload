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

## Docker Compose 部署

安装 Docker Engine 和 Compose 插件。在项目根目录复制 `.env.example`，填写 `SAU_WEB_USERNAME` 和 `SAU_WEB_PASSWORD`，然后启动服务。

```bash
cp -n .env.example .env
chmod 600 .env
# 编辑 .env，填写工作台账号和密码
docker compose up -d --build --wait
docker compose logs -f web
```

容器内由单个 Gunicorn worker 提供工作台和 API，并运行发布队列与账号定时检测。镜像包含 Chromium、FFmpeg 和文章渲染依赖，浏览器默认无头运行，需要扫码时在工作台任务中查看二维码。

默认只绑定宿主机的 `127.0.0.1:5409`。已有 Nginx 时，把工作台的前端、登录和 API 请求都转给该地址。若旧的宿主机后端正在占用 5409，先运行 `./start_backend.sh stop`，再启动容器。也可以在 `.env` 中设置 `SAU_WEB_PORT` 使用其他端口，并同步更新 Nginx。生产容器已内置构建后的前端。

```nginx
location / {
    proxy_pass http://127.0.0.1:5409;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 21g;
    proxy_request_buffering off;
    proxy_read_timeout 300s;
    proxy_buffering off;
}
```

Compose 将项目目录下的 `db/`、`cookies/`、`cookiesFile/`、`videoFile/` 和 `uploads/` 挂载到容器。使用现有项目目录部署时，账号分组、登录会话和历史素材会沿用原有文件。重新构建前先等正在发布的任务结束，任务队列和任务日志保存在运行进程内。停止服务用 `docker compose down`，查看状态用 `docker compose ps`。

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

## 域名访问验证

工作台默认使用 `publish.zijing.org.cn`。更换域名时，在 `.env` 中设置 `SAU_WEB_PUBLIC_HOST`，只填域名，并让 Nginx 的 `server_name` 使用同一个值。

Linux 直接启动时也可将 `.env.example` 复制为项目根目录的 `.env`，填写 `SAU_WEB_USERNAME` 和 `SAU_WEB_PASSWORD`。已有 `.env` 可直接沿用。进程环境变量优先，其次是 `.env`，最后是 `conf.py`。修改后重启后端。
域名入口通过 `/sign-in` 页面登录，支持 HTTP 和 HTTPS。登录会话有效期为 12 小时，重启后端后需重新登录。页面、API、视频预览和下载共用同一会话。
配置 Nginx 反向代理时保留访问域名、协议和 Cookie：

```nginx
proxy_set_header Host $host;
proxy_set_header X-Forwarded-Proto $scheme;
```

公网 HTTP 入口可在 Nginx 重定向到 HTTPS。由 Nginx 统一提供站点时，将请求转给
Flask 或 Vite，使页面和 API 都经过验证。

## 账号维护与发布

- 「账号维护」中可创建分组、移动账号、手动检查或选择分组后登录。登录成功会保存新会话并安排复查。服务运行期间，每个会话按最近检查时间每隔 30 分钟检查一次；后台串行运行，前台任务执行时暂停发起新的自动检查。
- 「发布视频」和「发布图文」分别显示对应平台操作，图文入口也包含文章发布。视频页可多选平台和账号分组，按匹配的账号串行处理同一份素材，并为每个账号显示结果。已有任务执行时，新任务会排在队尾。排队中的任务可以取消。任务记录显示标题和时长，排队和执行中可预览视频。图文页按分组选择单个账号。
- 分组与检查记录保存在 `db/web_accounts.db`，会话保存在 `cookies/<分组名>/<平台>_<别名>.json`。未分组账号使用 `cookies/未分组/`。启动后会归档已有的平铺会话，在工作台移动分组时会一起移动会话和相邻的账号绑定文件。
- 工作台上传的任务素材放在 `uploads/<分组名>/任务-*/`，未分组用 `未分组`。多组选中时使用硬链接共享素材，任务完成或取消后清理临时素材。旧素材上传接口可传 `group_id`，文件保存在 `videoFile/<分组名>/`。

## 使用

1. 先选择平台和「登录 / 更新会话」，填写账号别名并在打开的浏览器窗口完成登录。已有 CLI 会话可直接按别名选用。哔哩哔哩登录需要交互式终端，运行 `sau bilibili login --account 账号别名` 后即可回到 Web 检查并发布。
2. 选择发布操作，填写该平台的必填参数。正文配图可用相对路径，并通过「正文配图目录」上传对应目录。渲染 Markdown 前先在「文章工具」安装渲染依赖。
3. 提交后查看任务日志、命令退出状态和可用的结果文件。工作台一次运行一项任务，最近 12 项任务随服务进程保留，重启前可下载所需结果。

支持仅准备、草稿、查询选项或定时发布的平台会显示相应选项。抖音和快手的 CLI 发布命令会提交发布或定时发布。命令完成后可在日志中查看平台返回的提交、草稿或核验状态。

## 使用旧版数据

新版工作台无需初始化旧版数据库。已有的 `db/database.db`、`cookiesFile/`、`videoFile/` 可以继续保留：

- 在抖音、快手、视频号或小红书的账号栏选择「迁移会话」，将兼容的旧会话复制到工作台的分组目录。旧版登录入口新建的会话放在 `cookiesFile/未分组/`。如果旧会话过期或格式不兼容，重新登录即可。
- 视频发布表单可直接选择旧素材库里仍存在的文件。侧栏的旧版入口保留旧数据界面。旧版扫码和会话检查还需要旧版 Playwright、`xhs` 依赖及相应浏览器。

平台安装和操作细节见 [CLI 使用指南](./CLI.md)。
