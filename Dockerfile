FROM node:24-slim AS ui
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

FROM python:3.12-slim
RUN pip install --no-cache-dir "uv>=0.11,<0.12"
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY app ./app
COPY data ./data
COPY --from=ui /web/dist ./web/dist
EXPOSE 8000
CMD ["uv", "run", "--no-sync", "uvicorn", "--factory", "app.api:create_app", "--host", "0.0.0.0", "--port", "8000"]
