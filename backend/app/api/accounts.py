from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, func, select

from app.core.database import begin_immediate_if_sqlite
from app.core.security import (
    account_in_session,
    check_manager,
    hash_password,
    require_manager_role,
)
from app.models import Account, LoginSession
from app.schemas.accounts import AccountCreate, AccountPatch, AccountResponse

router = APIRouter(prefix="/accounts", tags=["accounts"])


@router.get("", dependencies=[Depends(require_manager_role)])
def list_accounts(request: Request) -> list[AccountResponse]:
    with request.app.state.session_factory() as db:
        return [
            AccountResponse.model_validate(account)
            for account in db.scalars(select(Account).order_by(Account.id))
        ]


@router.post("", status_code=201, dependencies=[Depends(require_manager_role)])
def create_account(payload: AccountCreate, request: Request) -> AccountResponse:
    password_hash = hash_password(payload.password.get_secret_value())
    with request.app.state.session_factory() as db, begin_immediate_if_sqlite(db):
        check_manager(account_in_session(request, db))
        if db.scalar(select(Account.id).where(Account.username == payload.username)) is not None:
            raise HTTPException(409, "用户名已存在")
        account = Account(username=payload.username, password_hash=password_hash, role=payload.role)
        db.add(account)
        db.commit()
        return AccountResponse.model_validate(account)


@router.patch("/{account_id}", dependencies=[Depends(require_manager_role)])
def patch_account(account_id: int, payload: AccountPatch, request: Request) -> AccountResponse:
    password_hash = hash_password(payload.password.get_secret_value()) if payload.password else None
    with request.app.state.session_factory() as db, begin_immediate_if_sqlite(db):
        check_manager(account_in_session(request, db))
        account = db.get(Account, account_id)
        if account is None:
            raise HTTPException(404, "账号不存在")
        role = payload.role if payload.role is not None else account.role
        active = payload.is_active if payload.is_active is not None else account.is_active
        if account.role == "manager" and account.is_active and (role != "manager" or not active):
            others = db.scalar(select(func.count()).select_from(Account).where(
                Account.id != account_id, Account.role == "manager", Account.is_active.is_(True),
            ))
            if not others:
                raise HTTPException(409, "至少保留一位启用的管理员")
        if role != account.role or active != account.is_active or password_hash is not None:
            db.execute(delete(LoginSession).where(LoginSession.account_id == account_id))
        account.role = role
        account.is_active = active
        if password_hash is not None:
            account.password_hash = password_hash
        db.commit()
        return AccountResponse.model_validate(account)
