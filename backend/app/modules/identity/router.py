import hashlib
import os
import secrets
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from pydantic import BaseModel, EmailStr, StringConstraints, field_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import bind_workspace, database, now
from app.modules.identity.models import Membership, Organization, RefreshSession, User
from app.modules.identity.phone import Phone, PhoneUpdate

router = APIRouter()
Db = Annotated[Session, Depends(database)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
passwords = PasswordHash.recommended()
dummy_hash = passwords.hash(secrets.token_urlsafe())
secret = os.getenv("JWT_SECRET") or secrets.token_urlsafe(48)
secure_cookie = os.getenv("APP_ENV") == "production"
if secure_cookie and len(os.getenv("JWT_SECRET", "")) < 32:
    raise RuntimeError("Production JWT_SECRET must have at least 32 characters")
origin = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")
cookie = "payrecover_refresh"
cookie_path = "/api/v1/auth"
bearer = HTTPBearer(auto_error=False)


class Credentials(BaseModel):
    email: EmailStr
    password: Annotated[str, StringConstraints(min_length=10, max_length=128)]
    phone: Phone = None


class Registration(Credentials):
    name: Name
    organization: Name


class CompanyInput(BaseModel):
    name: Name
    timezone: Annotated[str, StringConstraints(max_length=80)] = "Asia/Kolkata"

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("Use an IANA time zone such as Asia/Kolkata") from error
        return value


class CompanyView(CompanyInput):
    id: str
    currency: str


class Profile(BaseModel):
    id: str
    name: str
    email: str
    role: str
    phone: str | None = None
    organization: CompanyView


class AccessToken(BaseModel):
    access_token: str


def check_origin(request: Request):
    if request.headers.get("origin") != origin:
        raise HTTPException(403, "Request origin is not allowed")


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def issue_access(user_id, session_id):
    return {"access_token": jwt.encode(
        {"sub": user_id, "sid": session_id, "exp": now() + 900, "iss": "payrecover"},
        secret, algorithm="HS256",
    )}


def set_cookie(response, token, expires_at):
    response.set_cookie(cookie, token, max_age=max(0, expires_at - now()),
                        httponly=True, secure=secure_cookie, samesite="strict", path=cookie_path)


def start_session(db, response, user_id):
    token = secrets.token_urlsafe(48)
    session = RefreshSession(user_id=user_id, token_hash=digest(token), expires_at=now() + 604800)
    db.add(session)
    db.commit()
    set_cookie(response, token, session.expires_at)
    return issue_access(user_id, session.id)


def identity(db: Db, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    unauthorized = HTTPException(401, "Sign in to continue")
    if credentials is None:
        raise unauthorized
    try:
        claims = jwt.decode(credentials.credentials, secret, issuer="payrecover",
                            algorithms=["HS256"], options={"require": ["exp", "sub", "sid", "iss"]})
    except jwt.InvalidTokenError:
        raise unauthorized from None
    active_session = db.get(RefreshSession, claims["sid"])
    if (not active_session or active_session.revoked or active_session.user_id != claims["sub"]
            or active_session.expires_at <= now()):
        raise unauthorized
    user = db.get(User, active_session.user_id)
    if user is None:
        raise unauthorized
    return user


def workspace(request: Request, db: Db, user: Annotated[User, Depends(identity)]):
    query = select(Membership).where(Membership.user_id == user.id)
    if selected := request.headers.get("x-organization-id"):
        query = query.where(Membership.organization_id == selected)
    membership = db.scalars(query.order_by(Membership.organization_id).limit(1)).first()
    if membership is None:
        raise HTTPException(403, "Workspace access denied")
    bind_workspace(db, membership.organization_id)
    return membership


Workspace = Annotated[Membership, Depends(workspace)]


EDITOR_ROLES = frozenset({"owner", "admin", "accountant", "collector"})


def require_editor(member: Workspace):
    if member.role not in EDITOR_ROLES:
        raise HTTPException(403, "You do not have permission to edit buyers")
    return member


@router.post("/auth/register", response_model=AccessToken, status_code=201)
def register(body: Registration, response: Response, db: Db, _: Annotated[None, Depends(check_origin)]):
    user = User(name=body.name, email=body.email.lower(), password_hash=passwords.hash(body.password), phone=body.phone)
    organization = Organization(name=body.organization)
    db.add_all([user, organization])
    try:
        db.flush()
        db.add(Membership(user_id=user.id, organization_id=organization.id, role="owner"))
        return start_session(db, response, user.id)
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "This email is already registered") from None


@router.post("/auth/login", response_model=AccessToken)
def login(body: Credentials, response: Response, db: Db, _: Annotated[None, Depends(check_origin)]):
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not passwords.verify(body.password, user.password_hash if user else dummy_hash) or user is None:
        raise HTTPException(401, "Email or password is incorrect")
    fill_missing_phone(db, user.id, body.phone)
    return start_session(db, response, user.id)


def fill_missing_phone(db, user_id, phone):
    if phone:
        db.execute(update(User).where(User.id == user_id, User.phone.is_(None)).values(phone=phone))


@router.post("/auth/refresh", response_model=AccessToken)
def refresh(request: Request, response: Response, db: Db, _: Annotated[None, Depends(check_origin)]):
    old = request.cookies.get(cookie)
    if not old:
        raise HTTPException(401, "Session expired")
    token = secrets.token_urlsafe(48)
    session = db.execute(update(RefreshSession).where(
        RefreshSession.token_hash == digest(old), RefreshSession.revoked.is_(False),
        RefreshSession.expires_at > now(),
    ).values(token_hash=digest(token)).returning(
        RefreshSession.id, RefreshSession.user_id, RefreshSession.expires_at,
    )).one_or_none()
    if session is None:
        raise HTTPException(401, "Session expired")
    db.commit()
    set_cookie(response, token, session.expires_at)
    return issue_access(session.user_id, session.id)


@router.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, db: Db, _: Annotated[None, Depends(check_origin)]):
    if old := request.cookies.get(cookie):
        db.execute(update(RefreshSession).where(RefreshSession.token_hash == digest(old)).values(revoked=True))
        db.commit()
    response.delete_cookie(cookie, path=cookie_path, secure=secure_cookie, httponly=True, samesite="strict")


@router.get("/auth/me", response_model=Profile)
def me(db: Db, user: Annotated[User, Depends(identity)], member: Workspace):
    return {"id": user.id, "name": user.name, "email": user.email, "role": member.role, "phone": user.phone,
            "organization": db.get(Organization, member.organization_id)}


@router.get("/auth/phone", response_model=PhoneUpdate)
def account_phone(user: Annotated[User, Depends(identity)]):
    return PhoneUpdate(phone=user.phone)


@router.patch("/auth/phone", response_model=PhoneUpdate)
def update_account_phone(body: PhoneUpdate, db: Db, user: Annotated[User, Depends(identity)]):
    user.phone = body.phone
    db.commit()
    return body


@router.get("/organizations/current", response_model=CompanyView)
def company(db: Db, member: Workspace):
    return db.get(Organization, member.organization_id)


@router.patch("/organizations/current", response_model=CompanyView)
def update_company(body: CompanyInput, db: Db, member: Workspace):
    if member.role not in {"owner", "admin"}:
        raise HTTPException(403, "Only workspace administrators can edit settings")
    record = db.get(Organization, member.organization_id)
    record.name = body.name
    record.timezone = body.timezone
    db.commit()
    return record
