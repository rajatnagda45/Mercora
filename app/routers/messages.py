"""Feedback and session messages endpoints."""

import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.core.langsmith import _get_langsmith_client
from app.core.logger import get_logger
from app.core.users import get_current_user_id, owner_refusal
from app.db.database import SessionLocal
from app.models.feedback import UserFeedback
from app.models.message import Message
from app.models.session import Session
from app.schemas.chat import SessionMessagesResponse

logger = get_logger("app.main")
router = APIRouter()


class FeedbackRequest(BaseModel):
    run_id: str
    score: int  # 1 = thumbs up, -1 = thumbs down


@router.post("/api/feedback")
def submit_feedback(body: FeedbackRequest, request: Request):
    """Store thumbs-up/down in the DB; also forward to LangSmith when configured."""
    user_id = get_current_user_id(request)
    db = SessionLocal()
    try:
        db.add(UserFeedback(id=str(uuid.uuid4()), run_id=body.run_id, user_id=user_id, score=body.score))
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Feedback DB error | run_id={body.run_id} | error={e}")
    finally:
        db.close()
    client = _get_langsmith_client()
    if client:
        try:
            client.create_feedback(run_id=body.run_id, key="user_feedback", score=body.score)
        except Exception as e:
            logger.warning(f"LangSmith feedback skipped | run_id={body.run_id} | error={e}")
    return {"ok": True}


@router.get("/messages/{session_id}", response_model=SessionMessagesResponse)
def get_session_messages(session_id: str, request: Request):
    db = SessionLocal()
    try:
        session = db.query(Session).filter(Session.session_id == session_id).first()
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        refusal = owner_refusal(session, get_current_user_id(request))
        if refusal:
            raise HTTPException(status_code=403, detail=refusal)
        messages = db.query(Message).filter(Message.session_id == session_id).order_by(Message.created_at.asc()).all()
        return SessionMessagesResponse(session_id=session_id, user_id=session.user_id, messages=messages)
    finally:
        db.close()
