"""`get_db` usa un pool propio, distinto del que usa el resto de la app."""
from app import db
from app.api import deps
from app.config import settings


def test_get_db_usa_pool_propio(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db_dsn", f"sqlite:///{tmp_path}/p.db")
    db.get_engine.cache_clear()
    db.get_sessionmaker.cache_clear()
    db.get_request_sessionmaker.cache_clear()
    try:
        gen = deps.get_db()
        s = next(gen)
        assert s.get_bind() is not db.get_engine()
        assert s.get_bind() is db.get_request_sessionmaker().kw["bind"]
        gen.close()
    finally:
        db.get_engine.cache_clear()
        db.get_sessionmaker.cache_clear()
        db.get_request_sessionmaker.cache_clear()
