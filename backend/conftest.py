"""Give the tests their own key and database, so they never touch real data."""
import os
import tempfile

os.environ["ENVIRONMENT"] = "prod"
os.environ["SECRET_KEY"] = "test-only-key-that-is-long-enough-for-hs256"
os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/test.db"
