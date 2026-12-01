FROM node:22.21.1-bookworm AS builder

WORKDIR /frontend
COPY sau_frontend/package.json .
RUN npm install --no-audit --no-fund
COPY sau_frontend .
RUN npm run build

FROM python:3.10.19-bookworm

WORKDIR /app

ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
    SAU_WEB_CONTAINER=1

COPY --from=builder /usr/local/bin/node /usr/local/bin/node
COPY --from=builder /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm

COPY . .
COPY --from=builder /frontend/dist /app/sau_frontend/dist

RUN cp conf.example.py conf.py \
    && pip install --no-cache-dir '.[web]' \
    && patchright install --with-deps chromium

EXPOSE 5409

CMD ["python", "sau_backend.py"]
