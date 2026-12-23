from __future__ import annotations

import hashlib
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.time_utils import utcnow
from app.models import UserIdentity


def _slugify_account(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", raw.strip()).strip("_").lower()
    if cleaned:
        return cleaned
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:8]
    return f"sb_{digest}"


def resolve_or_create_user(
    db: Session,
    *,
    shenbing_account: str | None = None,
    name: str | None = None,
    employee_id: str | None = None,
    git_email: str | None = None,
    role: str = "developer",
) -> UserIdentity | None:
    """SortingHat-style identity resolution without unsafe homonym merging.

    Rules:
    - Strong identifiers (`shenbing_account`, `employee_id`, `git_email`) take precedence.
    - If a strong identifier (`shenbing_account` or `employee_id`) is supplied and does not match
      any existing user, NEVER merge into an existing user by display name alone (prevents merging
      two different developers who share the same Chinese name).
    - If only `name` is supplied, reuse an existing user ONLY when exactly 1 user has that name;
      otherwise create a `pending_review` identity record.
    - NEVER fabricate fake `@corp.example.com` emails.
    """
    acc = (shenbing_account or "").strip()
    display_name = (name or "").strip()
    emp_id = (employee_id or "").strip()
    email = (git_email or "").strip().lower()

    if not any([acc, display_name, emp_id, email]):
        return None

    user: UserIdentity | None = None
    has_strong_key = bool(acc or emp_id)

    if acc:
        user = db.scalar(select(UserIdentity).where(UserIdentity.shenbing_account == acc))
    if user is None and emp_id:
        user = db.scalar(select(UserIdentity).where(UserIdentity.employee_id == emp_id))
    if user is None and email:
        candidates = list(db.scalars(select(UserIdentity)))
        for cand in candidates:
            if email in [e.lower() for e in (cand.git_emails or [])]:
                user = cand
                break

    # Name-only fallback is allowed ONLY when no strong account/employee_id was supplied
    # AND the display name uniquely identifies a single existing record.
    ambiguous_homonym = False
    if user is None and not has_strong_key and display_name:
        same_name = list(
            db.scalars(select(UserIdentity).where(UserIdentity.name == display_name))
        )
        if len(same_name) == 1:
            user = same_name[0]
        elif len(same_name) > 1:
            ambiguous_homonym = True

    if user is not None:
        updated = False
        if email and email not in [e.lower() for e in (user.git_emails or [])]:
            user.git_emails = [*list(user.git_emails or []), email]
            updated = True
        if display_name and user.name == user.shenbing_account:
            user.name = display_name
            updated = True
        if updated:
            user.updated_at = utcnow()
        return user

    # Auto-create identity record for newly discovered member
    seed_key = acc or emp_id or email or display_name
    resolved_account = acc or _slugify_account(seed_key)
    resolved_name = display_name or resolved_account

    if db.scalar(select(UserIdentity).where(UserIdentity.shenbing_account == resolved_account)):
        entropy = f"{resolved_name}:{emp_id}:{email}:{utcnow().timestamp()}"
        suffix = hashlib.sha1(entropy.encode("utf-8")).hexdigest()[:6]
        resolved_account = f"{resolved_account}_{suffix}"

    if emp_id:
        resolved_emp_id = emp_id
    else:
        digest = hashlib.sha1(resolved_account.encode("utf-8")).hexdigest()[:6].upper()
        resolved_emp_id = f"AUTO-{digest}"
        if db.scalar(select(UserIdentity).where(UserIdentity.employee_id == resolved_emp_id)):
            extra = hashlib.sha1(f"{resolved_account}:{utcnow().timestamp()}".encode()).hexdigest()[
                :4
            ].upper()
            resolved_emp_id = f"AUTO-{digest}-{extra}"

    confidence = "verified" if has_strong_key else "pending_review"
    if ambiguous_homonym:
        confidence = "pending_review"

    emails = [email] if email else []
    now = utcnow()
    user = UserIdentity(
        employee_id=resolved_emp_id,
        name=resolved_name,
        role=role,
        shenbing_account=resolved_account,
        git_emails=emails,
        identity_confidence=confidence,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    db.add(user)
    db.flush()
    return user
