FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends tini curl ca-certificates git bubblewrap && rm -rf /var/lib/apt/lists/*
COPY *.py *.html icon.svg LICENSE /app/
COPY gemini /app/gemini
COPY docker /app/docker
ENV PUID=1000 PGID=1000 RABBLE_TOOLS="claude codex agy" PYTHONDONTWRITEBYTECODE=1
VOLUME /data
WORKDIR /folder
EXPOSE 8460
HEALTHCHECK --start-period=30s CMD curl -sf -o /dev/null http://127.0.0.1:8460/icon.svg
ENTRYPOINT ["tini", "--", "sh", "/app/docker/start.sh"]
