FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY scripts ./scripts
RUN chmod -R a+rX /app && uv sync --frozen --no-dev --no-editable
RUN useradd -r -u 10001 app && mkdir /data && chown app /data
USER app
ENV PATH="/app/.venv/bin:$PATH" TASK_STAB_DB=/data/task-stab.db
VOLUME /data
EXPOSE 8000
CMD ["task-stab"]
