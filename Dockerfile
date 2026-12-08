ARG SAU_BUILD_ACR_REGISTRY=registry-vpc.cn-hangzhou.aliyuncs.com
ARG SAU_BUILD_ACR_NAMESPACE=
ARG SAU_BUILD_NODE_IMAGE=mirror.ccs.tencentyun.com/library/node:22.21.1-bookworm
ARG SAU_BUILD_PYTHON_IMAGE=mirror.ccs.tencentyun.com/library/python:3.10.19-bookworm
ARG ACR_NODE_IMAGE=${SAU_BUILD_ACR_NAMESPACE:+${SAU_BUILD_ACR_REGISTRY}/${SAU_BUILD_ACR_NAMESPACE}/node:22.21.1-bookworm}
ARG ACR_PYTHON_IMAGE=${SAU_BUILD_ACR_NAMESPACE:+${SAU_BUILD_ACR_REGISTRY}/${SAU_BUILD_ACR_NAMESPACE}/python:3.10.19-bookworm}

FROM ${ACR_NODE_IMAGE:-${SAU_BUILD_NODE_IMAGE}} AS builder

WORKDIR /frontend
COPY sau_frontend/package.json .
RUN npm install --no-audit --no-fund
COPY sau_frontend .
RUN npm run build

FROM ${ACR_PYTHON_IMAGE:-${SAU_BUILD_PYTHON_IMAGE}}

WORKDIR /app

ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
    SAU_WEB_CONTAINER=1 \
    TINI_KILL_PROCESS_GROUP=1 \
    PYTHONUNBUFFERED=1

ARG PIP_INDEX_URL
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install 'setuptools==80.9.0' 'wheel==0.45.1'

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg xvfb xauth xdotool openbox \
    && rm -rf /var/lib/apt/lists/*

# Install runtime dependencies from project metadata before copying app code.
COPY pyproject.toml README.md /tmp/sau-package/
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --no-build-isolation '/tmp/sau-package[web]' 'gunicorn==23.0.0' \
    && python -m pip uninstall -y social-auto-upload

RUN patchright install --with-deps chromium
COPY deploy/chromium-external-protocols.json /etc/chromium/policies/managed/sau-external-protocols.json

# Bundle biliup so Bilibili publish jobs do not need to download from GitHub
# at runtime (the production host may not have access to GitHub Releases).
COPY vendor/biliup/biliupR-v1.3.8-x86_64-linux.tar.xz /tmp/biliup.tar.xz
RUN mkdir -p /opt/biliup/linux-x86_64 \
    && tar -xJf /tmp/biliup.tar.xz --strip-components=1 -C /opt/biliup/linux-x86_64 \
    && chmod +x /opt/biliup/linux-x86_64/biliup \
    && rm /tmp/biliup.tar.xz

COPY --from=builder /usr/local/bin/node /usr/local/bin/node
COPY --from=builder /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm

COPY . .
COPY --from=builder /frontend/dist /app/sau_frontend/dist

RUN cp conf.example.py conf.py \
    && python -m pip install --no-cache-dir --no-build-isolation --no-deps .

RUN python sau_cli.py article setup

EXPOSE 5409

CMD ["xvfb-run", "-a", "-s", "-screen 0 1600x1000x24 -nolisten tcp", "sh", "-c", "openbox --sm-disable & exec \"$@\"", "sau-web", "gunicorn", "--bind", "0.0.0.0:5409", "--workers", "1", "--threads", "8", "--graceful-timeout", "30", "sau_backend:create_web_service()"]
