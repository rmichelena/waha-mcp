FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && mkdir /data && chown 10001:10001 /data
COPY --chmod=0444 bridge.py inventory.py staging.py staging_callback.py ./
USER 10001:10001
CMD ["python", "-B", "staging.py"]
