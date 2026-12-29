# The agent service (ADR-0029): FastAPI on uvicorn. ONE image, two runtimes.
#
#   Lambda       the AWS Lambda Web Adapter (an extension in /opt/extensions) starts uvicorn and
#                turns each invocation into an HTTP request to it on :8080. Nothing else differs.
#   ECS Fargate  the same CMD; the load balancer calls :8080 and checks /healthz.
#
# Built by CodeBuild on an ARM machine (infra/service/buildspec.yml), never on a laptop, from the
# source zip infra/package_service_source.py makes. That zip lays out the build context as:
#   Dockerfile, requirements.txt, app/ (the code, specs, skills, the warehouse, the document index)
# app/ holds exactly what the chat Lambda zip holds, so the image and the zip run the same files.

# Docker's official Python image, from the ECR Public mirror (no Docker Hub pull limits in CodeBuild).
# Debian 13 (trixie), not 12: the first build on bookworm scanned 17 HIGH findings, all in the base
# OS (glibc, krb5, pam, sqlite3, util-linux, zlib), none in our Python packages. 7 Dec 2026.
FROM public.ecr.aws/docker/library/python:3.12-slim-trixie

# Security updates for the base OS at build time. Python's sqlite3 module links the system
# libsqlite3, and this product runs on SQLite, so the OS layer is part of our attack surface.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# The Lambda Web Adapter. On ECS it is never started: only Lambda runs extensions.
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:0.9.1 /lambda-adapter /opt/extensions/lambda-adapter

ARG GIT_COMMIT=unknown
# AWS_LWA_*: the adapter's settings (port, and the readiness path it polls before the first request).
# HOME and DEMO_WORKDIR: on Lambda only /tmp is writable; the service copies the warehouse there.
ENV GIT_COMMIT=${GIT_COMMIT} \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PYTHONPATH=/app \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8080 \
    AWS_LWA_PORT=8080 \
    AWS_LWA_READINESS_CHECK_PATH=/healthz \
    HOME=/tmp \
    DEMO_WORKDIR=/tmp/demo

# Dependencies first: this layer is reused while only the code changes. The list is pinned and
# complete (infra/linux_deps.py service), so --no-deps; --only-binary fails loudly on a missing wheel.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --only-binary=:all: --no-deps -r /tmp/requirements.txt && rm /tmp/requirements.txt

WORKDIR /app
COPY app/ /app/

# Non-root. Files stay root-owned and read-only to the service; it writes only under /tmp.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin agent
USER 10001

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"]

# --proxy-headers: trust X-Forwarded-* from the load balancer or the adapter.
# --timeout-keep-alive 75: longer than the load balancer's 60 s idle timeout, so the balancer
# always closes first (otherwise it can reuse a connection uvicorn just closed: a 502).
CMD ["uvicorn", "agentic_reporting.api.service:app", "--host", "0.0.0.0", "--port", "8080", \
     "--proxy-headers", "--forwarded-allow-ips", "*", "--timeout-keep-alive", "75", "--no-server-header"]
