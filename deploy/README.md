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

## 中国大陆服务器的基础镜像

构建优先使用阿里云 ACR。Dockerfile 默认使用杭州内网地址 `registry-vpc.cn-hangzhou.aliyuncs.com`。如果通过公网拉取，在项目目录的 `.env` 设置 `SAU_BUILD_ACR_REGISTRY=registry.cn-hangzhou.aliyuncs.com`。[阿里云 ACR 域名说明](https://help.aliyun.com/zh/acr/user-guide/use-an-image-domain-name-of-a-personal-edition-instance-to-access-an-enterprise-edition-instance)

将 Docker Hub 的 `library/node:22.21.1-bookworm` 和 `library/python:3.10.19-bookworm` 同步到同一命名空间下的 `node` 和 `python` 仓库。在 `.env` 将 `SAU_BUILD_ACR_NAMESPACE` 设置为这个命名空间的名称，例如 `base`。部署账号需能拉取这两个仓库的镜像。[阿里云 ACR 制品订阅](https://help.aliyun.com/zh/acr/user-guide/subscribe-to-image-tags)

未配置 ACR 命名空间时，Dockerfile 默认从 Amazon ECR Public 拉取这两个 Docker 官方镜像。若旧的 `.env` 中仍有指向 `mirror.ccs.tencentyun.com` 的 `SAU_BUILD_NODE_IMAGE` 或 `SAU_BUILD_PYTHON_IMAGE`，移除这两项即可使用默认值。也可以为它们指定服务器能访问的完整镜像地址。[Docker 官方镜像在 Amazon ECR Public 的发布说明](https://aws.amazon.com/blogs/containers/docker-official-images-now-available-on-amazon-elastic-container-registry-public/)

配置后用 `docker compose build web` 验证构建。
