FROM python:3.9-slim

LABEL maintainer="your-email@example.com"

WORKDIR /app

# Install dependencies
RUN pip3 install --no-cache-dir flask redis jsonpickle minio requests

# Copy REST server code
COPY rest-server.py /app/

# Expose port
EXPOSE 5000

# Run server
CMD ["python3", "rest-server.py"]