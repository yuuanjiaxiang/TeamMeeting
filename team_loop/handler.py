from http.server import BaseHTTPRequestHandler
from .handlers.feedback import FeedbackHandlerMixin
from .handlers.ai_audit import AiAuditHandlerMixin
from .handlers.followup import FollowupHandlerMixin
from .handlers.forum_reads import ForumReadsHandlerMixin
from .handlers.meeting_batch import MeetingBatchHandlerMixin

from .handlers import (
    AccountsHandlerMixin,
    CollaborationHandlerMixin,
    OperationsHandlerMixin,
    RequestHandlerMixin,
    SystemHandlerMixin,
)


class Handler(
    FeedbackHandlerMixin,
    AiAuditHandlerMixin,
    RequestHandlerMixin,
    FollowupHandlerMixin,
    ForumReadsHandlerMixin,
    MeetingBatchHandlerMixin,
    AccountsHandlerMixin,
    CollaborationHandlerMixin,
    OperationsHandlerMixin,
    SystemHandlerMixin,
    BaseHTTPRequestHandler,
):
    """Composed HTTP handler; domain behavior lives in focused mixins."""

    pass
