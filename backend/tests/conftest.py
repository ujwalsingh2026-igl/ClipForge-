"""Pytest fixtures for isolated async API and DB testing."""

from pathlib import Path
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.seed import seed_defaults
from app.db.session import Base, get_engine, get_session_factory, reset_db_engine
from app.main import create_app


@pytest_asyncio.fixture()
async def test_app(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "test_clipforge.db"
    storage_dir = tmp_path / "storage"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("DATABASE_SYNC_URL", f"sqlite:///{db_path.as_posix()}")
    monkeypatch.setenv("LOCAL_STORAGE_ROOT", str(storage_dir))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-at-least-32-chars-long-1234")
    monkeypatch.setenv("APP_ENV", "test")

    get_settings.cache_clear()
    reset_db_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}")

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with get_session_factory()() as db:
        await seed_defaults(db)

    app = create_app()
    yield app
    await engine.dispose()
    get_settings.cache_clear()


@pytest_asyncio.fixture()
async def client(test_app) -> AsyncClient:
    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
