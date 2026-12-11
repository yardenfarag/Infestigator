"""Code shared by every Infestigator service: boundary errors, JSON logging, correlation IDs."""

from infestigator_common.correlation import (
    CORRELATION_HEADER,
    get_correlation_id,
    is_valid_correlation_id,
    new_correlation_id,
    set_correlation_id,
)
from infestigator_common.errors import Boundary, BoundaryError
from infestigator_common.logs import configure_logging

__all__ = [
    "CORRELATION_HEADER",
    "Boundary",
    "BoundaryError",
    "configure_logging",
    "get_correlation_id",
    "is_valid_correlation_id",
    "new_correlation_id",
    "set_correlation_id",
]
