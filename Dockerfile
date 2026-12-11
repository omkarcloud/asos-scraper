FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1

COPY requirements.txt .

RUN python -m pip install --no-cache-dir -r requirements.txt

RUN mkdir app
WORKDIR /app
COPY . /app

EXPOSE 8000

# No browser needed: the scraper calls the same JSON endpoints asos.com's own pages
# call, over plain HTTP from your own connection.
CMD ["python", "run.py"]
