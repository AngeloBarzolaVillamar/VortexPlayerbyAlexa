FROM python:3.11-slim

# Instalar FFmpeg, Deno (runtime JS requerido por yt-dlp EJS) y dependencias del sistema
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    curl \
    unzip \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL https://github.com/denoland/deno/releases/latest/download/deno-x86_64-unknown-linux-gnu.zip -o /tmp/deno.zip \
    && unzip -o /tmp/deno.zip -d /usr/local/bin \
    && chmod +x /usr/local/bin/deno \
    && rm /tmp/deno.zip

WORKDIR /app

# Copiar e instalar dependencias de Python
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copiar el código fuente
COPY app ./app

# Crear directorios para caché y cookies
RUN mkdir -p /var/media/cache /etc/alexa-media

ENV MEDIA_CACHE_DIR=/var/media/cache
ENV MEDIA_PUBLIC_URL=https://alexa.tu-dominio.com/media
ENV COOKIES_FILE=/etc/alexa-media/cookies.txt
ENV VERIFY_ALEXA_SIGNATURE=true

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
