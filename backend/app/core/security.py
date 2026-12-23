from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Generator
from datetime import timedelta

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import begin_immediate_if_sqlite
from app.core.time_utils import utcnow
from app.models import Account, LoginSession

SESSION_COOKIE = "deveff_session"
SESSION_TTL = timedelta(days=7)
PASSWORD_ITERATIONS = 600_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    algorithm, iterations, salt, expected = encoded.split("$")
    if algorithm != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
    return hmac.compare_digest(digest.hex(), expected)


def session_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def request_session_digest(request: Request) -> str:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise HTTPException(401, "请登录工作台")
    return session_digest(token)


def account_in_session(request: Request, db: Session) -> Account:
    account = db.scalar(
        select(Account)
        .join(LoginSession)
        .where(
            LoginSession.token_digest == request_session_digest(request),
            LoginSession.expires_at > utcnow(),
            Account.is_active.is_(True),
        )
    )
    if account is None:
        raise HTTPException(401, "工作台会话已失效")
    return account


def get_current_account(request: Request) -> Account:
    with request.app.state.session_factory() as db:
        return account_in_session(request, db)


def check_manager(account: Account) -> None:
    if account.role != "manager":
        raise HTTPException(403, "需要管理员权限")


def require_manager_role(account: Account = Depends(get_current_account)) -> None:
    check_manager(account)


def get_manager_write_db(
    request: Request,
    _manager: None = Depends(require_manager_role),
) -> Generator[Session, None, None]:
    with request.app.state.session_factory() as db, begin_immediate_if_sqlite(db):
        check_manager(account_in_session(request, db))
        yield db


def verify_web_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin == request.app.state.settings.deveff_origin:
        return
    if origin is not None or request.method not in {"GET", "HEAD", "OPTIONS"}:
        raise HTTPException(403, "请求来源与工作台地址不一致")
