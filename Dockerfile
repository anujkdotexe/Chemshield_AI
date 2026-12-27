FROM python:3.12-slim

WORKDIR /app
# Install system-wide: some hosts (Vercel) run the container as their own user,
# which cannot see packages installed under one user's home directory.
ENV HOME=/home/app PYTHONUNBUFFERED=1
RUN useradd --create-home app && chown app /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

USER app
COPY --chown=app . .
# Build the regulatory search index (also downloads the embedding model into the image),
# then let the runtime user read both, whoever it is.
RUN python -m src.scripts.ingest && chmod -R a+rX /app /home/app

ENV HOST=0.0.0.0 PORT=7860 ENV=production
EXPOSE 7860
CMD ["python", "run.py"]
