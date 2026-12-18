# A fake OpenAI-compatible LLM for the test suite (standard library only).
FROM python:3.12-slim

WORKDIR /app
COPY src/ ./src/

EXPOSE 8080

CMD ["python", "-u", "src/stub_llm.py"]
