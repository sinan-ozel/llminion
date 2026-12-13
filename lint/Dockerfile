FROM python:3.12-slim

WORKDIR /workspace

COPY pyproject.toml README.md LICENSE /workspace/
COPY server/ /workspace/server/

RUN pip install --no-cache-dir -e ".[dev]"

COPY lint/lint.sh /lint.sh
RUN chmod +x /lint.sh

CMD ["/lint.sh"]
