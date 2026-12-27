FROM python:3.12-slim

WORKDIR /app
RUN useradd --create-home app && chown app /app
USER app
ENV PATH="/home/app/.local/bin:$PATH" PYTHONUNBUFFERED=1

COPY --chown=app requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

COPY --chown=app . .
# Build the regulatory search index (also downloads the embedding model into the image).
RUN python -m src.scripts.ingest

ENV HOST=0.0.0.0 PORT=7860 ENV=production
EXPOSE 7860
CMD ["python", "run.py"]
