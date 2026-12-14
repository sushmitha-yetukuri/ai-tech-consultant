FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ ./app/
COPY agents/ ./agents/
COPY prompts/ ./prompts/
COPY transcripts/ ./transcripts/
ENTRYPOINT ["python", "-m", "app.run"]
