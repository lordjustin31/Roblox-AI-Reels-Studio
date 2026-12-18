"""SQLAlchemy models for Roblox AI Reels Studio."""

from datetime import datetime
from sqlalchemy import Column, Integer, String, Text, DateTime, func

try:
    from .database import Base
except ImportError:
    from database import Base


class Project(Base):
    """Project model storing project management data in SQLite."""

    __tablename__ = "projects"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False, index=True)
    description = Column(Text, nullable=True)
    status = Column(String(50), nullable=False, default="planning", index=True)
    duration = Column(Integer, nullable=False, default=0)  # in seconds
    created_at = Column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )