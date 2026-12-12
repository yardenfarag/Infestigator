"""What every HTTP service shares: the correlation ID middleware and the error response shape.

Kept apart from the rest of ``infestigator_common`` so that code with no HTTP side, such as a
queue worker's message handling, does not import a web framework.
"""

from infestigator_common.web.error_handlers import error_response, register_error_handlers
from infestigator_common.web.middleware import RequestContextMiddleware

__all__ = ["RequestContextMiddleware", "error_response", "register_error_handlers"]
