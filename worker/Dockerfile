FROM python:3.9

LABEL maintainer="your-email@example.com"

WORKDIR /app

# Install system dependencies for DEMUCS
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
RUN pip3 install --no-cache-dir \
    redis \
    jsonpickle \
    minio \
    requests \
    demucs

# Copy worker code
COPY worker.py /app/

# Run worker
CMD ["python3", "worker.py"]