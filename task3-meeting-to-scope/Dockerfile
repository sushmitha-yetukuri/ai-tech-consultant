FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ ./app/
COPY approval/ ./approval/
COPY agents/ ./agents/
COPY evaluation/ ./evaluation/
COPY prompts/ ./prompts/
COPY scope_diff/ ./scope_diff/
COPY transcripts/ ./transcripts/
COPY ui/ ./ui/
EXPOSE 8100
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100"]
