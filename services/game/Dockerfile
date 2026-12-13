# syntax=docker/dockerfile:1
# Build from the repository root:  docker build -f services/game/Dockerfile .
# The root is the build context because the game service depends on the shared packages and
# on the content files.

# --- Stage 1: install dependencies into a virtual environment ---------------------------------
FROM python:3.14-slim AS builder

# Copy the uv binary from its official image. Pinned to the version this repo was locked with.
COPY --from=ghcr.io/astral-sh/uv:0.13.14 /uv /bin/uv

# Compile .py files to bytecode now, so the service starts faster.
# Copy files into the environment (the default, hard links, does not work across image layers).
# Never download a different Python: use the one in this image.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
COPY packages/contracts packages/contracts
COPY packages/common packages/common
COPY services/game services/game

# --frozen: install exactly what uv.lock says. --no-dev: leave out test and lint tools.
# --no-editable: copy our packages into the environment, so the final image needs no source tree.
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable --package infestigator-game

# --- Stage 2: the image that runs ---------------------------------------------------------------
# Starting again from a clean base keeps uv, caches and source files out of the final image.
FROM python:3.14-slim

# Run as an unprivileged user, so a bug in the service cannot act as root in the container.
RUN useradd --system --uid 10001 --no-create-home app
COPY --from=builder /app/.venv /app/.venv
# The cases, cards and catalogs the game is played with.
COPY content /app/content

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    CONTENT_DIR=/app/content

USER app

# The list form runs Python directly, with no shell in between, so it receives Docker's stop
# signal (SIGTERM) and can shut down gracefully.
CMD ["python", "-m", "game"]
