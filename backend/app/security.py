"""Authentication (OIDC SSO: Microsoft Entra ID, Google Workspace), sessions, RBAC and meeting ACLs.

Access model
  * org role:     admin (policies, users, usage, audit) | member
  * meeting role: owner | editor | viewer, stored per email in meeting_access. Participants get viewer.
  Admins do NOT get transcript access by virtue of being admins - content is need-to-know.
"""
import logging
from functools import lru_cache

import httpx
from authlib.integrations.base_client import OAuthError
from authlib.integrations.starlette_client import OAuth
from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select

from .config import settings
from .integrations import TEAMS_SCOPES
from .models import DEFAULT_POLICY, Meeting, MeetingAccess, Org, User, audit, get_db, now

ROLE_RANK = {"viewer": 1, "editor": 2, "owner": 3}
router = APIRouter(prefix="/auth", tags=["auth"])
log = logging.getLogger("auth")
# Why a sign-in at Microsoft or Google didn't work, as a code the sign-in page puts into words
REFUSED = {"Your email domain is not allowed": "domain", "Account disabled": "disabled", "Verified email required": "unverified"}
STOPPED = {"access_denied": "cancelled", "mismatching_state": "expired"}


# ------------------------------------------------------------------ crypto for stored OAuth tokens

@lru_cache
def _fernet():
    key = settings().fernet_key
    return Fernet(key.encode()) if key else None


def encrypt(s: str | None) -> str | None:
    f = _fernet()
    return f.encrypt(s.encode()).decode() if (s and f) else None  # no key (dev) -> don't store tokens


def decrypt(s: str | None) -> str | None:
    f = _fernet()
    return f.decrypt(s.encode()).decode() if (s and f) else None


# ------------------------------------------------------------------ dependencies

def current_user(request: Request, db=Depends(get_db)) -> User:
    uid = request.session.get("uid")
    user = db.get(User, uid) if uid else None
    if not user or not user.active:
        raise HTTPException(401, "Not signed in")
    return user


def require_admin(user: User = Depends(current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(403, "Admins only")
    return user


def readable_ids(user: User):
    """SELECT of meeting ids this user may read. Used by every read path, including search and Q&A."""
    return (select(Meeting.id).join(MeetingAccess, MeetingAccess.meeting_id == Meeting.id)
            .where(MeetingAccess.email == user.email, Meeting.org_id == user.org_id))


def meeting_for(db, user: User, meeting_id: int, need: str = "viewer") -> Meeting:
    row = db.execute(select(Meeting, MeetingAccess.role).join(MeetingAccess, MeetingAccess.meeting_id == Meeting.id)
                     .where(Meeting.id == meeting_id, Meeting.org_id == user.org_id,
                            MeetingAccess.email == user.email)).first()
    if not row:
        raise HTTPException(404, "Meeting not found")  # same answer for "missing" and "forbidden"
    if ROLE_RANK[row[1]] < ROLE_RANK[need]:
        raise HTTPException(403, f"Requires {need} access")
    return row[0]


def grant(db, meeting: Meeting, email: str, role: str):
    email = email.strip().lower()
    acc = db.get(MeetingAccess, (meeting.id, email))
    if acc is None:
        db.add(MeetingAccess(meeting_id=meeting.id, email=email, role=role))
    elif ROLE_RANK[role] > ROLE_RANK[acc.role]:
        acc.role = role


# ------------------------------------------------------------------ login

@lru_cache
def oauth() -> OAuth:
    s, o = settings(), OAuth()
    if s.microsoft_client_id:
        o.register("microsoft", client_id=s.microsoft_client_id, client_secret=s.microsoft_client_secret,
                   # Use your tenant id (not "common"/"organizations") so issuer validation is strict.
                   server_metadata_url=f"https://login.microsoftonline.com/{s.microsoft_tenant}/v2.0/"
                                       ".well-known/openid-configuration",
                   client_kwargs={"scope": f"openid email profile offline_access Calendars.ReadWrite Mail.Send {TEAMS_SCOPES}"})
    if s.google_client_id:
        o.register("google", client_id=s.google_client_id, client_secret=s.google_client_secret,
                   server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
                   # Meet and Drive: to fetch the recordings Meet makes itself, when there is no Recall.ai bot.
                   client_kwargs={"scope": "openid email profile https://www.googleapis.com/auth/calendar.events "
                                           "https://www.googleapis.com/auth/meetings.space.readonly "
                                           "https://www.googleapis.com/auth/drive.meet.readonly"},
                   authorize_params={"access_type": "offline", "prompt": "consent"})
    return o


def sign_in(db, request: Request, email: str, name: str, idp: str, refresh_token: str | None = None) -> User:
    s = settings()
    email = email.strip().lower()
    domain = email.rsplit("@", 1)[-1]
    allowed = [d.strip().lower() for d in s.allowed_email_domains.split(",") if d.strip()]
    if allowed and domain not in allowed:
        raise HTTPException(403, "Your email domain is not allowed")
    org = db.scalar(select(Org).where(Org.domain == domain))
    first_in_org = org is None
    if org is None:
        org = Org(name=domain.split(".")[0].title(), domain=domain, policy=dict(DEFAULT_POLICY))
        db.add(org)
        db.flush()
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        admins = {e.strip().lower() for e in s.bootstrap_admins.split(",") if e.strip()}
        is_admin = email in admins if admins else first_in_org  # explicit list wins over "first one in"
        user = User(org_id=org.id, email=email, name=name or email.split("@")[0], idp=idp,
                    role="admin" if is_admin else "member")
        db.add(user)
    if user.active is False:  # new rows are None until flushed
        raise HTTPException(403, "Account disabled")
    user.last_login, user.idp = now(), idp
    if refresh_token:
        user.refresh_token_enc = encrypt(refresh_token)
    db.flush()
    request.session.clear()
    request.session["uid"] = user.id
    audit(db, user, "login", idp, ip=request.client.host if request.client else None)
    db.commit()
    return user


@router.get("/providers")
def providers():
    s = settings()
    return {"microsoft": bool(s.microsoft_client_id), "google": bool(s.google_client_id),
            "dev": s.dev_login and not s.is_prod}


@router.get("/login/{provider}")
async def login(provider: str, request: Request):
    client = oauth().create_client(provider)
    if client is None:
        raise HTTPException(404, "Provider not configured")
    try:
        return await client.authorize_redirect(request, f"{settings().base_url}/auth/callback/{provider}")
    except httpx.HTTPError as e:  # its sign-in details didn't load
        log.warning("sign-in with %s failed: %s", provider, e)
        return RedirectResponse("/?signin=failed")


@router.get("/callback/{provider}")
async def callback(provider: str, request: Request, db=Depends(get_db)):
    client = oauth().create_client(provider)
    if client is None:
        raise HTTPException(404, "Provider not configured")
    # The browser arrives here from Microsoft or Google: whatever went wrong, it lands on a page that says so, not on an error
    try:
        token = await client.authorize_access_token(request)
        info = token.get("userinfo") or {}
        email = info.get("email") or info.get("preferred_username")
        if not email or (provider == "google" and not info.get("email_verified")):
            raise HTTPException(403, "Verified email required")
        sign_in(db, request, email, info.get("name", ""), provider, token.get("refresh_token"))
    except HTTPException as e:
        return RedirectResponse(f"/?signin={REFUSED.get(e.detail, 'failed')}")
    except Exception as e:  # noqa: BLE001 - cancelled, came back too late, no answer, or a token that fails its checks
        log.warning("sign-in with %s failed: %s", provider, e, exc_info=not isinstance(e, (OAuthError, httpx.HTTPError)))
        return RedirectResponse(f"/?signin={STOPPED.get(getattr(e, 'error', None), 'failed')}")
    return RedirectResponse("/")


class DevLogin(BaseModel):
    email: str
    name: str = ""


@router.post("/dev-login")
def dev_login(body: DevLogin, request: Request, db=Depends(get_db)):
    s = settings()
    if not s.dev_login or s.is_prod:
        raise HTTPException(404)
    u = sign_in(db, request, body.email, body.name, "dev")
    return {"id": u.id, "email": u.email, "role": u.role}


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}
