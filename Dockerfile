# One image for both the viewer and the CLI (`python -m stanner ...`).
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN useradd --create-home app && mkdir data && chown app data
USER app

CMD ["python", "web/app.py"]
