# Live OCR testing app (upload a document -> Tesseract OCR -> 46-check analysis + dashboard).
# Used by render.yaml; works on any Docker host. The D3 results repo is cloned next to the app
# because the "Adobe Scan D3" tab reads ../Group7_D3.
FROM python:3.13-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-osd git ca-certificates \
 && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 app
WORKDIR /home/app

ARG D3_REPO=https://github.com/NavaneethPuklath/group7-d3-ocr-automation.git
RUN git clone --depth 1 "$D3_REPO" Group7_D3 && rm -rf Group7_D3/.git

WORKDIR /home/app/cmpe287-ocr-testing
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN chown -R app:app /home/app
USER app

# Free-tier memory (512 MB): render PDF pages at 150 DPI and cap pages at 1200 px (measured peak ~360 MB
# for a 12-page scan; full quality needs ~900 MB). Remove these on a larger instance.
# Free tier CPU is 0.1 of a core: run Tesseract single-threaded (its threads otherwise fight over the
# slice and crawl) and give each call 5x the normal time limit.
ENV PYTHONUNBUFFERED=1 OCR_PROVIDER=tesseract OCRTEST_DOC_DPI=150 OCRTEST_MAX_PAGE_PX=1200 \
    OMP_THREAD_LIMIT=1 OCRTEST_TESSERACT_TIMEOUT_SCALE=5
EXPOSE 8000
# Render (and most hosts) pass the port in $PORT
CMD ["sh", "-c", "uvicorn src.api.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
