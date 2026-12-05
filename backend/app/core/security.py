from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from app.core.config import get_settings

ALGORITHM = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashed.encode())


def create_access_token(subject: str, role: str, token_version: int = 0) -> str:
    s = get_settings()
    exp = datetime.now(timezone.utc) + timedelta(minutes=s.jwt_expire_minutes)
    return jwt.encode({"sub": subject, "role": role, "tv": token_version, "exp": exp}, s.jwt_secret,
                      algorithm=ALGORITHM)


def password_problem(pw: str) -> str | None:
    """Minimal password policy for dashboard-managed accounts."""
    if len(pw) < 10:
        return "password must be at least 10 characters"
    if pw.isalpha() or pw.isdigit():
        return "password must mix letters with digits or symbols"
    return None


def decode_token(token: str) -> dict:
    return jwt.decode(token, get_settings().jwt_secret, algorithms=[ALGORITHM])
