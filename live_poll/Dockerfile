FROM python:3.13-slim
WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    "qrcode[pil]>=8.0" \
    "reportlab>=4.2.0" \
    "pillow>=10.0.0" \
    "chromadb>=1.0.0" \
    "cryptography>=44.0.0" \
    "pydantic>=2.0.0" \
    "python-dotenv>=1.0.1" \
    "requests>=2.32.0" \
    "psycopg[binary]>=3.2.0" \
    "pytest>=8.3.0"

COPY . /app/
# Pre-download & extract ONNX model once into /app/.onnx_cache (zero runtime downloads!)
RUN python cache_onnx.py
ENV PYTHONUNBUFFERED=1 MALLOC_ARENA_MAX=2
EXPOSE 8765
CMD ["python", "poll_server.py"]
