"""Import every model so Base.metadata knows all tables (used by Alembic and tests)."""

from app.database.base import Base
from app.models.audit import AuditLog
from app.models.chat import Conversation, Escalation, Feedback, Message, ReviewBatch
from app.models.document import Chunk, Document
from app.models.search import GlossaryTerm, SearchTerm
from app.models.user import BackupCode, EmailToken, RefreshToken, User, UserSession
from app.models.verified import VerifiedAnswer, VerifiedAnswerSource
from app.models.workspace import FeatureFlag, Workspace

__all__ = [
    "AuditLog",
    "BackupCode",
    "Base",
    "Chunk",
    "Conversation",
    "Document",
    "EmailToken",
    "Escalation",
    "FeatureFlag",
    "Feedback",
    "GlossaryTerm",
    "Message",
    "RefreshToken",
    "ReviewBatch",
    "SearchTerm",
    "User",
    "UserSession",
    "VerifiedAnswer",
    "VerifiedAnswerSource",
    "Workspace",
]
