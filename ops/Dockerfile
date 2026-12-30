FROM python:3.13-slim
WORKDIR /app
COPY ops/pyproject.toml ops/pyproject.toml
COPY ops/searchops ops/searchops
RUN pip install --no-cache-dir -e ops && useradd --system searchops
COPY platform/src/main/resources/index/products.json platform/src/main/resources/index/products.json
COPY db db
USER searchops
