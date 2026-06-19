FROM python:3.12-slim

# ffmpeg is used for clean MP3 concatenation (audio.combine_mp3_chunks).
# libpq is needed at runtime by psycopg2.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libpq5 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DJANGO_SETTINGS_MODULE=hark_project.settings

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8000

# Default: run migrations then the web server. The worker service overrides this.
CMD ["sh", "-c", "python manage.py migrate --noinput && gunicorn hark_project.wsgi:application --bind 0.0.0.0:8000"]
