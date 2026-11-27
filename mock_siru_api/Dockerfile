FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml .
COPY mock_siru_api ./mock_siru_api
RUN pip install --no-cache-dir .
EXPOSE 8081
CMD ["uvicorn", "mock_siru_api.app:app", "--host", "0.0.0.0", "--port", "8081"]
