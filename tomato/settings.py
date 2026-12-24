"""Local-development settings for the contract-only prototype."""
import os
import secrets


def env_flag(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).lower() in ("1", "true", "yes", "on")


# Without an explicit key, the prototype generates a temporary development key.
# A stable, privately configured key is required before real auth or deployment.
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY") or secrets.token_urlsafe(50)
DEBUG = env_flag("DJANGO_DEBUG")
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
    if host.strip()
]
ROOT_URLCONF = "tomato.urls"
INSTALLED_APPS = ["api"]
MIDDLEWARE = ["django.middleware.security.SecurityMiddleware"]
APPEND_SLASH = False
ASGI_APPLICATION = "tomato.asgi.application"
WSGI_APPLICATION = "tomato.wsgi.application"
DATABASES = {}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"

EVAL_ENABLED = env_flag("EVAL_ENABLED")
PAYMENT_WEBHOOK_SECRET = os.getenv("PAYMENT_WEBHOOK_SECRET", "")
