FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY ingestion ./ingestion
COPY multimodal ./multimodal
COPY retrieval ./retrieval
COPY ui ./ui
COPY prompts ./prompts
COPY scheduler ./scheduler
COPY evaluation ./evaluation
COPY migrations ./migrations
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=10 CMD python -c "import urllib.request as u; u.urlopen('http://localhost:8000/health', timeout=2)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
