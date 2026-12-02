FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 pgt \
    && useradd --uid 10001 --gid pgt --no-create-home pgt \
    && mkdir /data /app/staticfiles \
    && chown pgt:pgt /data /app/staticfiles
COPY --chown=pgt:pgt . .
USER pgt
EXPOSE 8000
CMD ["sh", "scripts/start.sh"]
