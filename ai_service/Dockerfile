FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml .
RUN mkdir siru_ai && touch siru_ai/__init__.py && pip install --no-cache-dir . && rm -rf siru_ai
COPY . .
RUN pip install --no-cache-dir --no-deps .
EXPOSE 8080
CMD ["uvicorn", "siru_ai.app:app", "--host", "0.0.0.0", "--port", "8080"]
