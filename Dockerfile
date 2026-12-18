FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.17 /uv /usr/local/bin/
WORKDIR /demo
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen && useradd -m demo
COPY --chown=demo . .
ENV PATH="/demo/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1
ENV RUFF_CACHE_DIR=/tmp/ruff MYPY_CACHE_DIR=/tmp/mypy PYTEST_ADDOPTS="-p no:cacheprovider"
USER demo
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--no-access-log"]
