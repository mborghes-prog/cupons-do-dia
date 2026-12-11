# Conector Juno Cupons (MCP) — somente biblioteca padrao do Python 3.12.
FROM python:3.12-slim

# curl: necessario pro health check HTTP do Coolify (a imagem slim nao traz curl/wget).
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY server.py offers.json ./

# 0.0.0.0 e obrigatorio dentro do container (o default do server.py e 127.0.0.1).
ENV HOST=0.0.0.0 \
    PORT=8787 \
    RATE_LIMIT_PER_MIN=60

EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/health', timeout=4)"

CMD ["python3", "server.py"]
