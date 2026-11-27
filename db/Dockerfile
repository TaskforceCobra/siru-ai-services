FROM python:3.11-slim
RUN pip install --no-cache-dir "psycopg[binary]==3.2.*"
WORKDIR /app
COPY . .
CMD ["python", "migrate.py", "up"]
