FROM python:3.12-alpine AS builder
WORKDIR /build
RUN apk add --no-cache gcc musl-dev libffi-dev
COPY requirements-worker.txt .
RUN pip install --no-cache-dir --prefix=/install -r requirements-worker.txt

FROM python:3.12-alpine AS final
WORKDIR /app
RUN apk add --no-cache tini
COPY --from=builder /install /usr/local
COPY worker ./worker
ENV PYTHONUNBUFFERED=1
EXPOSE 9100
# tini as PID 1: a bare `python -m worker.main` as PID 1 would make the
# process immune to signals like SIGSTOP, which the Linux kernel only
# delivers to a namespace's PID 1 if it has installed an explicit handler
# -- SIGSTOP can never have one (not even for a normal process). tini runs
# as PID 1 instead and forwards signals to the python child, which then
# sees ordinary, non-PID-1 signal semantics.
ENTRYPOINT ["/sbin/tini", "--"]
CMD ["python", "-m", "worker.main"]
