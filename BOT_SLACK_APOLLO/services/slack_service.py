import os as _os
import sys as _sys

try:
    from shared.slack_service import SlackService as _Base
    from shared.slack_service import EMOJI_REVIEWING, EMOJI_SUCCESS, EMOJI_ERROR
except ImportError:
    _root = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
    if _root not in _sys.path:
        _sys.path.insert(0, _root)
    from shared.slack_service import SlackService as _Base
    from shared.slack_service import EMOJI_REVIEWING, EMOJI_SUCCESS, EMOJI_ERROR

try:
    from ..config import settings
except ImportError:
    from config import settings


class SlackService(_Base):
    def __init__(self):
        super().__init__(token=settings.slack_bot_token)


__all__ = ["SlackService", "EMOJI_REVIEWING", "EMOJI_SUCCESS", "EMOJI_ERROR"]
