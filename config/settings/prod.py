# prod.py
from .base import *  # noqa

DEBUG = False
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Secure-cookie требуется при HTTPS. Для запуска без домена (чистый HTTP)
# задайте в .env DJANGO_SECURE_COOKIES=false
_secure = os.environ.get("DJANGO_SECURE_COOKIES", "true").lower() in ("1", "true", "yes", "on")
SESSION_COOKIE_SECURE = _secure
CSRF_COOKIE_SECURE = _secure