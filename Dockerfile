# valac-imports worker (APScheduler) + LibreOffice para la carta Art. 54.
# Sin verificar localmente (no hay Docker en la máquina de desarrollo; ver BLOCKERS.md).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends libreoffice-writer-nogui fonts-dejavu fonts-liberation \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY valac_imports/ valac_imports/
COPY valac_jewelry/ valac_jewelry/

RUN useradd --create-home worker
USER worker

CMD ["python", "-m", "valac_imports.worker"]
