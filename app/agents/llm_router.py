"""Compatibility module: the implementation lives in app.services.llm_router.

Aliasing the module object keeps legacy patch targets such as
``app.agents.llm_router._groq_result`` working identically.
"""

import sys

from app.services import llm_router as _impl

sys.modules[__name__] = _impl
