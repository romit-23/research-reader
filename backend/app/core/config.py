import os
import secrets
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
# Load .env from backend/ or project root
load_dotenv(BASE_DIR / ".env")
load_dotenv(BASE_DIR.parent / ".env")

STORAGE_DIR = BASE_DIR / "storage"
STORAGE_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_PATH = STORAGE_DIR / "reader.db"
_raw_db_url = os.getenv("DATABASE_URL")
if not _raw_db_url:
    DATABASE_URL = f"sqlite:///{DATABASE_PATH}"
elif _raw_db_url.startswith("postgres://"):
    # SQLAlchemy 2.0 requires postgresql:// instead of postgres://
    DATABASE_URL = _raw_db_url.replace("postgres://", "postgresql://", 1)
else:
    DATABASE_URL = _raw_db_url

# Environment mode: 'prod' (default: uses cloud API key path) or 'local' (uses local Ollama)
APP_ENV = os.getenv("APP_ENV", os.getenv("ENVIRONMENT", "prod")).strip().lower()
IS_PROD = APP_ENV != "local"  # defaults to True (prod)
IS_LOCAL = APP_ENV == "local"

# Control whether AI explanations display verbose 'Reason:' blocks in UI
SHOW_AI_REASONS = os.getenv("SHOW_AI_REASONS", "false").strip().lower() in ("true", "1", "yes")

# Provider environment key mappings for server-side testing & production
PROVIDER_ENV_KEYS = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "groq": "GROQ_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
}

# Security & JWT settings
# Values that have been published in this repository, so anyone could sign tokens with them.
_PUBLISHED_SECRET_KEYS = {
    "research-reader-secret-key-super-secure-change-in-prod-2026",
    "change-this-in-production-to-a-random-secret",
}
MIN_SECRET_KEY_LENGTH = 32

def load_secret_key(value: str | None, is_local: bool) -> str:
    """Return the token signing key, and refuse to run on a missing, short or published one.

    Local mode without a key gets a random one, so sessions end when the server restarts.
    """
    key = (value or "").strip()
    if not key and is_local:
        return secrets.token_urlsafe(48)
    if key in _PUBLISHED_SECRET_KEYS or len(key) < MIN_SECRET_KEY_LENGTH:
        raise RuntimeError(
            f"SECRET_KEY must be a private random value of at least {MIN_SECRET_KEY_LENGTH} characters. "
            'Create one with: python -c "import secrets; print(secrets.token_urlsafe(48))"'
        )
    return key

SECRET_KEY = load_secret_key(os.getenv("SECRET_KEY"), IS_LOCAL)
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 7 days

# The login token lives in a cookie that page scripts cannot read
SESSION_COOKIE = "reader_session"
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "true" if IS_PROD else "false").strip().lower() == "true"

# Wrong passwords allowed per account before logins pause
LOGIN_MAX_FAILURES = 10
LOGIN_WINDOW_SECONDS = 15 * 60

MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "50"))

# Admin authorization
_raw_admin_emails = os.getenv("ADMIN_EMAILS", "")
ADMIN_EMAILS = {e.strip().lower() for e in _raw_admin_emails.split(",") if e.strip()}

def _split_env(name: str) -> list[str]:
    return [item.strip().rstrip("/") for item in os.getenv(name, "").split(",") if item.strip()]

# Ollama servers this backend may call. Callers may pick one of these, never any other address:
# otherwise anyone could make the server send requests into its own private network (SSRF).
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "").strip().rstrip("/") or "http://localhost:11434"
OLLAMA_ALLOWED_URLS = {OLLAMA_BASE_URL, *_split_env("OLLAMA_ALLOWED_URLS")}

# Websites whose pages may call this API. Add your own with CORS_ORIGINS=https://a.com,https://b.com
CORS_ORIGINS = [
    *_split_env("CORS_ORIGINS"),
    "https://research-reader-psi.vercel.app",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
