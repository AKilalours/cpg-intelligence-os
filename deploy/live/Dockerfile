# The live upload-to-match API (docs/decisions.md 145) for a free Render web service.
# Only what the flow needs: Python, Tesseract, and the packages in deploy/live/requirements.lock.
# The database is separate (a free Neon Postgres); its URL comes from the CPGOS_DATABASE_URL secret at run time,
# never from this file or the repository.

# Debian 13 (trixie): its Tesseract is the 5.5 series the measured numbers were read with. Bookworm's 5.3
# missed an invoice number that 5.5 reads (decision 145, fix of 2026-12-16).
FROM python:3.12-slim-trixie
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY deploy/live/requirements.lock ./requirements.lock
RUN pip install --no-cache-dir --no-deps -r requirements.lock
COPY cpgos ./cpgos
# Readable by the unprivileged user whatever the build machine's file modes (a git clone gives 644; a working copy may not).
RUN chmod -R a+rX /app
# Refuse to build a server whose Tesseract is not the measured series (cpgos/live.py OCR_SERIES).
RUN PYTHONPATH=/app python -c "import sys; from cpgos import live; from cpgos.documents import ocr; v = ocr.tesseract_version(); p = live.ocr_problem(v); print('Tesseract', v); sys.exit('STOP: ' + p if p else 0)"
RUN useradd --create-home --uid 10001 live
USER live
ENV PYTHONPATH=/app PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OMP_THREAD_LIMIT=1
EXPOSE 8200
# One worker: the free instance has a fraction of one CPU, and the API reads one page at a time anyway.
CMD ["sh", "-c", "exec uvicorn cpgos.api.live:app --host 0.0.0.0 --port ${PORT:-8200} --workers 1 --limit-concurrency 32 --timeout-keep-alive 5 --no-server-header"]
