# Railway builds from the repository root. This image ships the discovery engine
# only: the customer demonstration workspace and its seeded workbooks were removed,
# so a deployment starts with an empty database and shows nothing it did not fetch.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/discovery_engine ./discovery_engine
COPY backend/gateway.py backend/release.py ./

RUN mkdir -p /app/data

# Railway supplies PORT; the default keeps `docker run` working locally.
ENV PORT=8000
EXPOSE 8000

CMD ["python", "release.py"]
