"""
Development-specific Django settings.
"""
from .base import *  # noqa: F401, F403

DEBUG = True

INSTALLED_APPS += ["cloudinary_storage", "cloudinary"]  # noqa: F405

cloudinary_credentials = {
    "CLOUD_NAME": env("CLOUDINARY_CLOUD_NAME", default=""),  # noqa: F405
    "API_KEY": env("CLOUDINARY_API_KEY", default=""),  # noqa: F405
    "API_SECRET": env("CLOUDINARY_API_SECRET", default=""),  # noqa: F405
}
CLOUDINARY_CONFIGURED = bool(env("CLOUDINARY_URL", default="")) or all(  # noqa: F405
    cloudinary_credentials.values()
)
if all(cloudinary_credentials.values()):
    CLOUDINARY_STORAGE = cloudinary_credentials

STORAGES = {
    "default": {
        "BACKEND": (
            "cloudinary_storage.storage.MediaCloudinaryStorage"
            if CLOUDINARY_CONFIGURED
            else "django.core.files.storage.FileSystemStorage"
        ),
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}

# CORS – allow all origins in development
CORS_ALLOW_ALL_ORIGINS = True

# Email backend for development
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"

# Logging
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "{levelname} {asctime} {module} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": "INFO",
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}
