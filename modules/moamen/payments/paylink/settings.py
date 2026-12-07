import os

SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")
DEBUG = os.environ.get("DEBUG", "0") == "1"
ALLOWED_HOSTS = ["*"]
INSTALLED_APPS = ["django.contrib.contenttypes", "django.contrib.auth", "rest_framework", "audit", "payments"]
MIDDLEWARE = []
ROOT_URLCONF = "paylink.urls"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "Africa/Cairo"
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql", "NAME": os.environ.get("POSTGRES_DB", "paylink"),
    "USER": os.environ.get("POSTGRES_USER", "paylink"), "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "paylink"),
    "HOST": os.environ.get("POSTGRES_HOST", "db"), "PORT": "5432", "ATOMIC_REQUESTS": False}}
REST_FRAMEWORK = {"DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema"}
