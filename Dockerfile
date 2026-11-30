FROM python:3.13-slim
WORKDIR /srv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY hexarad_xi ./hexarad_xi
COPY index.py .
VOLUME ["/data"]
EXPOSE 8000
# One worker: the SQLite file and the background Cricsheet job expect a single process.
CMD ["sh", "-c", "uvicorn hexarad_xi.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
