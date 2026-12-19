# FURSAH backend image. Build from fursah-starter/:
#   docker build -t fursah-api .
#   docker run -p 8000:8000 --env-file backend/.env fursah-api
#
# The layout mirrors the repo (backend/ next to data/) because config.py
# finds the project root three folders above itself and reads data/ from there.
FROM python:3.12-slim

WORKDIR /srv/fursah/backend

COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY data /srv/fursah/data

# The classroom settings from backend/.env.example, which never enters the image.
# The fictional data is dated for this clock; without it, most October deadlines have passed.
# A variable set on Render or passed with docker run --env-file replaces these.
ENV FURSAH_EVALUATION_TIME=2026-10-18T12:00:00+03:00 \
    FURSAH_MODEL_NAME=thinkingmachines/inkling-2-small \
    FURSAH_REASONING_EFFORT=low

# Render sets PORT; 8000 is the local default.
ENV PORT=8000
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
