FROM python:3.12-alpine AS builder
WORKDIR /build
RUN apk add --no-cache gcc musl-dev libffi-dev
COPY requirements-worker.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements-worker.txt

FROM python:3.12-alpine AS final
WORKDIR /app
COPY --from=builder /install /usr/local
COPY worker ./worker
ENV PYTHONUNBUFFERED=1
EXPOSE 9100
CMD ["python", "-m", "worker.main"]
