FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY server/ ./server/
RUN pip install --no-cache-dir -e ".[test]"

COPY tests/ ./tests/

EXPOSE 9000

CMD ["pytest", "-v", "tests/"]
