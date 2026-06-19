# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

import os


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "change-me-in-production")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 8  # 8 hours — matches legacy behavior

    # White-label branding — override via environment variables
    COMPANY_NAME = os.environ.get("COMPANY_NAME", "SISTUR")
    COMPANY_LOGO = os.environ.get("COMPANY_LOGO", "")  # URL; empty = SVG fallback

    # QR code encryption key — falls back to SECRET_KEY if not set.
    # Used by QRService to derive a Fernet key (SHA-256 → base64url).
    QR_SECRET_KEY = os.environ.get("QR_SECRET_KEY") or os.environ.get("SECRET_KEY", "change-me-in-production")

    # Token de autenticação para o serviço QR scanner (kiosk → API interna).
    QR_SERVICE_TOKEN = os.environ.get("QR_SERVICE_TOKEN", "")

    # Timezone padrão da aplicação (para exibição de horários)
    # Formato: "UTC-3" ou "America/Sao_Paulo" (IANA timezone)
    TIMEZONE = os.environ.get("TIMEZONE", "America/Sao_Paulo")  # GMT-3 (Brasília)

    # Chatwoot API — usado para busca de contatos pelo backend
    CHATWOOT_API_TOKEN = os.environ.get("CHATWOOT_API_TOKEN", "")
    CHATWOOT_ACCOUNT_ID = os.environ.get("CHATWOOT_ACCOUNT_ID", "1")

    # === IA interna do Sistur (LLMService) ===
    # Chave de API PRÓPRIA do Sistur — separada da chave do bot WhatsApp (n8n) para
    # rastrear o gasto real por aplicação no billing da OpenAI. Nunca commitar (Rule #3).
    # O LLMService lê via os.environ diretamente (Flask-free); estes campos espelham
    # a config para consistência com o restante do projeto.
    SISTUR_OPENAI_API_KEY = os.environ.get("SISTUR_OPENAI_API_KEY", "")
    SISTUR_OPENAI_MODEL = os.environ.get("SISTUR_OPENAI_MODEL", "gpt-4o-mini")
    SISTUR_OPENAI_EMBED_MODEL = os.environ.get(
        "SISTUR_OPENAI_EMBED_MODEL", "text-embedding-3-small"
    )
    SOCKETIO_ASYNC_MODE = os.environ.get("SOCKETIO_ASYNC_MODE", "eventlet")


class DevelopmentConfig(Config):
    DEBUG = True
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL",
        "mysql+mysqlconnector://root:root@localhost/sistur_dev",
    )
    # APScheduler — monitoramento de presença em background
    SCHEDULER_API_ENABLED = False
    SCHEDULER_EXECUTORS = {"default": {"type": "threadpool", "max_workers": 1}}
    SCHEDULER_JOB_DEFAULTS = {"coalesce": True, "max_instances": 1}


class ProductionConfig(Config):
    DEBUG = False
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL")
    # APScheduler — desabilita API pública; coalesce evita execuções duplicadas em multi-worker
    SCHEDULER_API_ENABLED = False
    SCHEDULER_EXECUTORS = {"default": {"type": "threadpool", "max_workers": 1}}
    SCHEDULER_JOB_DEFAULTS = {"coalesce": True, "max_instances": 1}


class TestingConfig(Config):
    TESTING = True
    DEBUG = True
    # In-memory SQLite — fast, isolated, no external dependencies
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    # Disable CSRF-equivalent protections in tests
    WTF_CSRF_ENABLED = False
    # Token fixo para testes do endpoint QR scanner
    QR_SERVICE_TOKEN = "test-qr-service-token"
    # Evita carregar eventlet durante pytest; produção/desenvolvimento seguem
    # usando o async mode padrão configurado em Config.
    SOCKETIO_ASYNC_MODE = "threading"
    # Scheduler NÃO é inicializado em modo de teste


config = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
    "default": DevelopmentConfig,
}
