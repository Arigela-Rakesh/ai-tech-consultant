FROM node:24-bookworm-slim AS node

FROM python:3.12-slim-bookworm
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node /usr/local/bin/node /usr/local/bin/node
WORKDIR /app
COPY run.py ./
COPY common ./common
COPY operator_ui ./operator_ui
COPY task1_knowledge ./task1_knowledge
COPY task2_inbox ./task2_inbox
COPY task3_scope ./task3_scope
COPY hosting/render_demo.py ./hosting/render_demo.py
RUN node --disable-warning=ExperimentalWarning -e "require('node:sqlite')" \
    && python -c "import sqlite3; sqlite3.connect(':memory:').execute('CREATE VIRTUAL TABLE probe USING fts5(text)')"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 10000
CMD ["python", "hosting/render_demo.py"]
