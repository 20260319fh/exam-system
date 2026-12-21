import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    # 生产环境请通过环境变量注入，不要在代码中写真实密钥/密码
    SECRET_KEY = os.environ.get("SECRET_KEY", "change-me-to-a-random-secret")
    MYSQL_HOST = os.environ.get("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT = int(os.environ.get("MYSQL_PORT", "3306"))
    MYSQL_USER = os.environ.get("MYSQL_USER", "root")
    MYSQL_PASSWORD = os.environ.get("MYSQL_PASSWORD", "your-mysql-password")
    MYSQL_DATABASE = os.environ.get("MYSQL_DATABASE", "exam_system")
    UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "uploads")
    MAX_CONTENT_LENGTH = 8 * 1024 * 1024
    ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = 8 * 3600
    SEED_DEMO_DATA = True
