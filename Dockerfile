FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Mount a persistent disk at /data so accounts and orders survive restarts.
ENV HOST=0.0.0.0 DB_PATH=/data/twiggy.db
RUN mkdir /data
CMD ["python", "-m", "app.server"]
