import os

os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///./test.db"
os.environ["BOOTSTRAP_ADMIN_EMAIL"] = "admin@test.local"
os.environ["BOOTSTRAP_ADMIN_PASSWORD"] = "test-pass"
os.environ["BROKER"] = "mock"

import pytest  # noqa: E402


@pytest.fixture
async def fresh_db():
    """Empty test database per test: close pooled connections before deleting the file."""
    from app.db.init_db import init_db
    from app.db.session import engine

    await engine.dispose()
    if os.path.exists("test.db"):
        os.remove("test.db")
    await init_db()
    yield
    await engine.dispose()
