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

ENV PYTHONUNBUFFERED=1 OCR_PROVIDER=tesseract
EXPOSE 8000
# Render (and most hosts) pass the port in $PORT
CMD ["sh", "-c", "uvicorn src.api.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
