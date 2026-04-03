FROM python:3.9-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY ml/ ./ml/
COPY data/ ./data/
COPY .env .

CMD ["python3", "ml/indexer_historique.py"]
