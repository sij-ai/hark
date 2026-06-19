"""Django settings for hark_project.

App configuration (RSS token, storage, external API keys) is loaded from
config.yaml via config.load_config(). That call also validates the secure token,
so an insecure/default token halts every management command, including the
server and worker — satisfying the "refuse to boot" requirement.

Infrastructure secrets (Postgres credentials, Django SECRET_KEY) come from
environment variables so they can vary per deployment.
"""

from __future__ import annotations

from pathlib import Path

from decouple import config as env

from config import load_config

BASE_DIR = Path(__file__).resolve().parent.parent

# --- App config from config.yaml (validates secure_token; may raise) ---------
CONFIG_PATH = env("HARK_CONFIG", default=str(BASE_DIR / "config.yaml"))
HARK_CONFIG = load_config(CONFIG_PATH)

# --- Core Django -------------------------------------------------------------
SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-insecure-key-change-in-prod")
DEBUG = env("DJANGO_DEBUG", default=True, cast=bool)
ALLOWED_HOSTS = env(
    "DJANGO_ALLOWED_HOSTS", default="*", cast=lambda v: [s.strip() for s in v.split(",")]
)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_rq",
    "feed",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "hark_project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "hark_project.wsgi.application"

# --- Database (Postgres via env) ---------------------------------------------
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB", default="hark"),
        "USER": env("POSTGRES_USER", default="hark"),
        "PASSWORD": env("POSTGRES_PASSWORD", default="hark"),
        "HOST": env("POSTGRES_HOST", default="localhost"),
        "PORT": env("POSTGRES_PORT", default="5432"),
    }
}

# --- django-rq ---------------------------------------------------------------
# REDIS_URL env var (set by Docker Compose) wins over config.yaml so the same
# config file works locally and in containers.
REDIS_URL = env("REDIS_URL", default=HARK_CONFIG.redis.url)
RQ_QUEUES = {
    "default": {
        "URL": REDIS_URL,
        "DEFAULT_TIMEOUT": 1800,
    },
}

# --- Email (SMTP for briefing receipts) --------------------------------------
# Use the real SMTP backend only when a host is configured; otherwise fall back
# to the console backend so the app never crashes trying to reach a mail server.
_email_cfg = HARK_CONFIG.email
if _email_cfg.smtp_configured:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_HOST = _email_cfg.smtp_host
    EMAIL_PORT = _email_cfg.smtp_port
    EMAIL_HOST_USER = _email_cfg.smtp_user
    EMAIL_HOST_PASSWORD = _email_cfg.smtp_pass
    EMAIL_USE_TLS = True
    DEFAULT_FROM_EMAIL = _email_cfg.from_address
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
    DEFAULT_FROM_EMAIL = _email_cfg.from_address or "hark@localhost"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
