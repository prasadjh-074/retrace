FROM python:3.12.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HF_HOME=/home/retrace/.cache/huggingface \
    OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt pyproject.toml ./
RUN python -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch==2.9.1 torchvision==0.24.1 \
    && python -m pip install --no-cache-dir -r requirements.txt
COPY src src
COPY migrations migrations
COPY experiments experiments
RUN python -m pip install --no-deps . && useradd --uid 10001 --create-home retrace \
    && mkdir -p /app/runtime/indexes /home/retrace/.cache/huggingface \
    && chown -R retrace:retrace /app/runtime /home/retrace/.cache
USER retrace
EXPOSE 8000
CMD ["uvicorn", "retrace.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
