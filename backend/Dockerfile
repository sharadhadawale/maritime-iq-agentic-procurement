FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Libraries the SQL Server driver needs, and the English data for OCR.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libltdl7 libkrb5-3 libgssapi-krb5-2 tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
ENV ERP_TESSDATA_DIR=/usr/share/tesseract-ocr/5/tessdata
WORKDIR /srv
COPY pyproject.toml ./
# Dependencies first, so code changes do not reinstall them.
RUN mkdir app && touch app/__init__.py && pip install --no-cache-dir -e .
# The embedding model is part of the image, so nothing is downloaded at run time.
ENV ERP_MODELS_DIR=/srv/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/srv/models')"
COPY app ./app
RUN useradd --system --no-create-home erp
USER erp
EXPOSE 8000
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
