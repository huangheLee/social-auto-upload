FROM node:22.21.1-bookworm AS builder

WORKDIR /frontend
COPY sau_frontend/package.json .
RUN npm install --no-audit --no-fund
COPY sau_frontend .
RUN npm run build

FROM python:3.10.19-bookworm

WORKDIR /app

ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
    SAU_WEB_CONTAINER=1 \
    PYTHONUNBUFFERED=1

ARG PIP_INDEX_URL
RUN python -m pip install --no-cache-dir 'setuptools==80.9.0' 'wheel==0.45.1'

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /usr/local/bin/node /usr/local/bin/node
COPY --from=builder /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm

COPY . .
COPY --from=builder /frontend/dist /app/sau_frontend/dist

RUN cp conf.example.py conf.py \
    && python -m pip install --no-cache-dir --no-build-isolation '.[web]' 'gunicorn==23.0.0'

RUN patchright install --with-deps chromium
RUN python sau_cli.py article setup

EXPOSE 5409

CMD ["gunicorn", "--bind", "0.0.0.0:5409", "--workers", "1", "--threads", "8", "--graceful-timeout", "30", "sau_backend:create_web_service()"]
