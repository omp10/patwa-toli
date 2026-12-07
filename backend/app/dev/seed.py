"""Creates the development test accounts in seeds/dev_users.json (python -m app.dev.seed).
Refuses to run outside APP_ENV=development, so these known passwords can never reach a server."""
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.models import Role, User
from app.db.session import SessionLocal

SEED = Path(__file__).resolve().parents[2] / "seeds" / "dev_users.json"


async def seed() -> list[str]:
    out = []
    async with SessionLocal() as s:
        for u in json.loads(SEED.read_text())["users"]:
            row = (await s.execute(select(User).where(User.email == u["email"]))).scalar_one_or_none()
            if row is None:
                s.add(User(email=u["email"], password_hash=hash_password(u["password"]), role=Role(u["role"])))
                out.append(f"created {u['email']} ({u['role']})")
            else:
                row.password_hash, row.role = hash_password(u["password"]), Role(u["role"])
                row.token_version = (row.token_version or 0) + 1
                out.append(f"reset {u['email']} ({u['role']})")
        await s.commit()
    return out


def main() -> None:
    if get_settings().app_env != "development":
        raise SystemExit("refusing: development seed accounts only load with APP_ENV=development")
    for line in asyncio.run(seed()):
        print(line)


if __name__ == "__main__":
    main()
