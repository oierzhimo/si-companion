FROM ollama/ollama:latest

RUN apt-get update && apt-get install -y --no-install-recommends python3 ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY app.py control.html entrypoint.sh /app/
RUN chmod +x /app/entrypoint.sh

ENV OLLAMA_HOST=127.0.0.1:11434 \
    OLLAMA_MODELS=/tmp/ollama_models \
    OLLAMA_KEEP_ALIVE=5m \
    SI_MODELS_DIR=/models \
    PORT=8080

EXPOSE 8080
ENTRYPOINT ["/app/entrypoint.sh"]
