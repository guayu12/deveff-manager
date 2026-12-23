from __future__ import annotations

import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, select

from app.core.database import begin_immediate_if_sqlite
from app.core.security import (
    SESSION_COOKIE,
    SESSION_TTL,
    account_in_session,
    get_current_account,
    hash_password,
    request_session_digest,
    session_digest,
    verify_password,
)
from app.core.time_utils import utcnow
from app.models import Account, LoginSession
from app.schemas.accounts import ChangePasswordRequest, LoginRequest, SessionAccount

router = APIRouter(prefix="/auth", tags=["auth"])


def clear_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        SESSION_COOKIE, httponly=True, secure=request.app.state.settings.secure_cookies,
        samesite="lax",
    )


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response) -> SessionAccount:
    factory = request.app.state.session_factory
    with factory() as db:
        snapshot = db.scalar(select(Account).where(Account.username == payload.username))
    if (
        snapshot is None or not snapshot.is_active
        or not verify_password(payload.password.get_secret_value(), snapshot.password_hash)
    ):
        raise HTTPException(401, "用户名或密码错误")
    token = secrets.token_urlsafe(32)
    with factory() as db, begin_immediate_if_sqlite(db):
        account = db.get(Account, snapshot.id)
        if (
            account is None or not account.is_active
            or account.password_hash != snapshot.password_hash
        ):
            raise HTTPException(401, "用户名或密码错误")
        now = utcnow()
        db.execute(delete(LoginSession).where(LoginSession.expires_at <= now))
        if previous := request.cookies.get(SESSION_COOKIE):
            db.execute(delete(LoginSession).where(
                LoginSession.token_digest == session_digest(previous),
            ))
        db.add(LoginSession(
            token_digest=session_digest(token), account_id=account.id, expires_at=now + SESSION_TTL,
        ))
        db.commit()
        result = SessionAccount.model_validate(account)
    response.set_cookie(
        SESSION_COOKIE, token, max_age=int(SESSION_TTL.total_seconds()), httponly=True,
        secure=request.app.state.settings.secure_cookies, samesite="lax",
    )
    return result


@router.get("/me")
def me(account: Account = Depends(get_current_account)) -> SessionAccount:
    return SessionAccount.model_validate(account)


@router.post("/logout", status_code=204, dependencies=[Depends(get_current_account)])
def logout(request: Request, response: Response) -> None:
    with request.app.state.session_factory() as db, begin_immediate_if_sqlite(db):
        account_in_session(request, db)
        db.execute(delete(LoginSession).where(
            LoginSession.token_digest == request_session_digest(request),
        ))
        db.commit()
    clear_cookie(response, request)


@router.post("/change-password", status_code=204)
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    snapshot: Account = Depends(get_current_account),
) -> None:
    if not verify_password(payload.current_password.get_secret_value(), snapshot.password_hash):
        raise HTTPException(403, "当前密码错误")
    password_hash = hash_password(payload.new_password.get_secret_value())
    with request.app.state.session_factory() as db, begin_immediate_if_sqlite(db):
        account = account_in_session(request, db)
        if account.id != snapshot.id or account.password_hash != snapshot.password_hash:
            raise HTTPException(401, "工作台会话已失效")
        account.password_hash = password_hash
        db.execute(delete(LoginSession).where(LoginSession.account_id == account.id))
        db.commit()
    clear_cookie(response, request)
