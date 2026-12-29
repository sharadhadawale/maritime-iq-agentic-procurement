FROM python:3.13-slim@sha256:8ecf205d1da0963036b80808e1d91b2a92c6eb305ecf9e663b5b4934e33d0f1f
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Libraries the SQL Server driver needs, and the English data for OCR.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libltdl7 libkrb5-3 libgssapi-krb5-2 tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
ENV ERP_TESSDATA_DIR=/usr/share/tesseract-ocr/5/tessdata
WORKDIR /srv
COPY pyproject.toml requirements.lock ./
# Dependencies first, so code changes do not reinstall them.
# Every package, also the indirect ones, must match the version and hash in the lock file.
RUN mkdir app && touch app/__init__.py \
    && pip install --no-cache-dir --require-hashes -r requirements.lock \
    && pip install --no-cache-dir --no-deps -e .
# The embedding model is part of the image, so nothing is downloaded at run time.
ENV ERP_MODELS_DIR=/srv/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/srv/models')"
COPY app ./app
RUN useradd --system --no-create-home erp
USER erp
EXPOSE 8000
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
