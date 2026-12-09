FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# pip needs Git to install the pinned OpenEvolve fork directly from GitHub.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN python -m pip install --no-cache-dir \
    "openevolve @ git+https://github.com/amirkowli36/openevolve.git@b5208b4d605e26f4383f0ea80fea02f06c9b217c"

WORKDIR /workspace

# Candidate and evaluation bundles are mounted read-only at runtime.
# Add project-specific evaluation dependencies in a derived image.
