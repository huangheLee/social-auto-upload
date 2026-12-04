# 运维管理

运维页面仅对已登录的工作台管理员开放。宿主机上的专用服务通过 Unix socket 接收固定的重启请求，在 `/data/source/social-auto-upload` 执行 `nohup sh update_docker.sh`。服务会保留最新一次日志，容器通过只读挂载的 socket 读取日志。重新创建 Web 容器后，原工作台会话失效。

「清理所有浏览器」在同一目录执行 `sh stop_browsers.sh`。清理范围由脚本和部署账号在宿主机上的进程权限决定。已安装重启服务的服务器拉取新代码后，需运行 `systemctl --user restart sau-restart-worker.service`，让服务加载清理命令。

在宿主机上，使用平时运行 `git pull` 和 `docker compose` 的部署账号安装服务。应先安装服务，再创建使用新 Compose 配置的 Web 容器。

```sh
cd /data/source/social-auto-upload
install -d -m 700 .ops-restart "$HOME/.config/systemd/user"
install -m 644 deploy/sau-restart-worker.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now sau-restart-worker.service
```

如果服务需要在部署账号退出后继续运行，由宿主机管理员为该账号启用 linger。若 `.ops-restart` 已由 Docker 创建，先由宿主机管理员将它交给部署账号。部署后，在工作台打开「用户 → 运维管理」即可查看状态和发起重启。
