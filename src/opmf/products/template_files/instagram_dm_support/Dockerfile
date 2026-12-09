FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN groupadd --system --gid 10001 bot \
    && useradd --system --uid 10001 --gid bot --home-dir /app bot \
    && mkdir -p /app/data \
    && chown -R bot:bot /app

COPY --chown=bot:bot bot.py /app/bot.py

USER 10001:10001

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-I", "/app/bot.py", "--check-config"]

CMD ["python", "-I", "/app/bot.py"]
