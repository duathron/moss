FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS builder
COPY --from=ghcr.io/astral-sh/uv@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af /uv /bin/uv
ENV UV_PYTHON_INSTALL_DIR=/opt/python \
    UV_PYTHON=3.14.10 \
    UV_PYTHON_PREFERENCE=only-managed \
    UV_COMPILE_BYTECODE=0
WORKDIR /app
RUN uv python install 3.14.10
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable
# /data is made here with its final mode and owner and reaches the image via the directory copy below.
RUN mkdir -p /data-skel/data && chmod 0700 /data-skel/data && chown 10001:10001 /data-skel/data

FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
COPY --from=builder /opt/python /opt/python
COPY --from=builder /app/.venv /app/.venv
# The CA list that came with this Python (pip's copy of the Mozilla list), at the one file its OpenSSL looks for.
COPY --from=builder \
    /opt/python/cpython-3.14.10-linux-*/lib/python3.14/site-packages/pip/_vendor/certifi/cacert.pem /etc/ssl/cert.pem
# No --chmod/--chown here: BuildKit in Docker 28 ignores --chmod for the copied directory itself (/data stays 0755).
COPY --from=builder /data-skel/ /
ENV PATH=/app/.venv/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
USER 10001:10001
CMD ["python", "-m", "moss", "--channel", "cli", "--db", "/data/moss.db"]
