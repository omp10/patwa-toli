from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_password
from app.db import models
from app.db.session import Base, SessionLocal, engine


async def init_db() -> None:
    # Postgres schema is owned by Alembic (`alembic upgrade head`, run by the `migrate` service).
    # Tests use SQLite, where tables are created directly from the models.
    if engine.dialect.name != "postgresql":
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    s = get_settings()
    if s.bootstrap_admin_email and s.bootstrap_admin_password:
        async with SessionLocal() as db:
            if (await db.execute(select(models.User).limit(1))).first() is None:
                db.add(models.User(
                    email=s.bootstrap_admin_email,
                    password_hash=hash_password(s.bootstrap_admin_password),
                    role=models.Role.admin,
                ))
                await db.commit()
