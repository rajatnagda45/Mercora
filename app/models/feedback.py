from sqlalchemy import Column, String, SmallInteger, DateTime
from sqlalchemy.sql import func
from app.db.database import Base


class UserFeedback(Base):
    __tablename__ = "user_feedback"

    id = Column(String, primary_key=True)
    run_id = Column(String, nullable=False, index=True)
    user_id = Column(String, nullable=False, index=True)
    score = Column(SmallInteger, nullable=False)  # 1 = thumbs up, -1 = thumbs down
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
