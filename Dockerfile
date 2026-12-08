FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive

WORKDIR /app

# Xvfb permite correr Chromium en modo visual virtual dentro de Railway (mejor compatibilidad anti-bot)
RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && python -m playwright install --with-deps chromium

COPY . .

RUN mkdir -p /app/data /app/browser_profile

EXPOSE 8765

CMD ["sh", "-c", "xvfb-run -a --server-args='-screen 0 1280x900x24' python app.py"]
