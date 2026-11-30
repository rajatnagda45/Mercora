"""User and session helpers shared by all chat endpoints."""

import os
import uuid
from datetime import datetime, timezone, timedelta
from typing import Optional

from fastapi import HTTPException, Request

from app.core.config import SESSION_EXPIRY_MINUTES
from app.core.jwt_utils import verify_access_token
from app.core.logger import get_logger, get_request_id
from app.models.message import Message
from app.models.session import Session
from app.models.user import User

logger = get_logger("app.main")


def get_current_user_id(request: Request) -> str:
    """Extract user_id from JWT token or X-User-ID header.

    Priority:
    1. JWT token (Authorization: Bearer <token>)
    2. X-User-ID header, only when ALLOW_X_USER_ID=true (tests and eval harnesses)
    3. Anonymous user
    """
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.replace("Bearer ", "")
        payload = verify_access_token(token)
        if payload:
            logger.info(f"request_id={get_request_id()} | Authenticated via JWT | user_id={payload.get('sub')}")
            return payload.get("sub")
        else:
            raise HTTPException(status_code=401, detail="Invalid or expired token")

    # X-User-ID names the caller without proof: only honoured in tests/eval (ALLOW_X_USER_ID=true)
    user_id = request.headers.get("x-user-id") if os.getenv("ALLOW_X_USER_ID", "").lower() == "true" else None
    if user_id:
        logger.warning(f"request_id={get_request_id()} | Using X-User-ID header (development mode) | user_id={user_id}")
        return user_id

    anon_user_id = f"anon-{str(uuid.uuid4())}"
    logger.info(f"request_id={get_request_id()} | Anonymous user | user_id={anon_user_id}")
    return anon_user_id


def get_or_create_user(db, user_id: str) -> User:
    user = db.query(User).filter(User.user_id == user_id).first()
    if not user:
        logger.info(f"request_id={get_request_id()} | Creating new user | user_id={user_id}")
        user = User(user_id=user_id)
        db.add(user)
        db.flush()
    return user


def is_guest(user_id: str) -> bool:
    return (user_id or "").startswith("anon-")


def owner_refusal(session: Session, user_id: str) -> Optional[str]:
    """A signed-in shopper's conversation answers only to them.  A guest gets a new id on every
    request, so a guest's conversation answers to whoever holds its session id."""
    if is_guest(session.user_id) or session.user_id == user_id:
        return None
    logger.warning(f"request_id={get_request_id()} | session {session.session_id} refused to {user_id}")
    return "This conversation belongs to another account."


def claim_session(session: Session, user_id: str) -> None:
    """Refuse another account's conversation; a guest who signs in keeps their conversation."""
    refusal = owner_refusal(session, user_id)
    if refusal:
        raise HTTPException(status_code=403, detail=refusal)
    if is_guest(session.user_id) and not is_guest(user_id):
        session.user_id = user_id


def get_or_create_session(db, session_id: Optional[str], user_id: str) -> Session:
    if session_id:
        session = db.query(Session).filter(Session.session_id == session_id).first()
        if not session:
            logger.info(
                f"request_id={get_request_id()} | Creating new session with provided id | session_id={session_id}"
            )
            session = Session(session_id=session_id, user_id=user_id)
            db.add(session)
            db.flush()
            return session

        expiry_cutoff = datetime.now(timezone.utc) - timedelta(minutes=SESSION_EXPIRY_MINUTES)
        last_active = session.last_active_at
        if last_active.tzinfo is None:
            last_active = last_active.replace(tzinfo=timezone.utc)
        if last_active < expiry_cutoff:
            logger.warning(
                f"request_id={get_request_id()} | Session expired | session_id={session_id}"
                f" | last_active_at={session.last_active_at}"
            )
            raise HTTPException(
                status_code=410,
                detail=f"Session expired. Last activity was more than {SESSION_EXPIRY_MINUTES} minutes ago."
                " Start a new session.",
            )

        claim_session(session, user_id)
        session.last_active_at = datetime.now(timezone.utc)
        db.flush()
        logger.info(f"request_id={get_request_id()} | Session resumed | session_id={session_id}")
        return session

    session = Session(session_id=str(uuid.uuid4()), user_id=user_id)
    db.add(session)
    db.flush()
    logger.info(f"request_id={get_request_id()} | New session created | session_id={session.session_id}")
    return session


def load_conversation_history(db, session_id: str, limit: int = 20) -> list:
    """Load the most recent messages for the session in chronological order."""
    messages = (
        db.query(Message)
        .filter(Message.session_id == session_id)
        .order_by(Message.created_at.desc())
        .limit(limit)
        .all()
    )
    return [{"role": msg.role, "content": msg.content} for msg in reversed(messages)]
