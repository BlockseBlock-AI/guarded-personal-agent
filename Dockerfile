FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GUARDED_AGENT_STATE=/state

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[llm,mcp]"

# The agent runs as an unprivileged user and can write to one directory only.
RUN useradd --create-home --uid 10001 agent && mkdir /state && chown agent /state
USER agent
VOLUME /state

ENTRYPOINT ["guarded-agent"]
CMD ["evals"]
