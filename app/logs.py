"""Keep location, network addresses and transport payloads out of routine logs."""

import logging


def _access(record: logging.LogRecord) -> bool:
    # The pinned Uvicorn AccessFormatter unpacks exactly five arguments.
    # Unknown layouts should never fall through to a raw request log.
    if not isinstance(record.args, tuple) or len(record.args) != 5:
        return False
    _, method, _, _, status = record.args
    if type(status) is not int or not 100 <= status <= 599:
        return False
    if method not in ("GET", "POST", "HEAD", "OPTIONS", "PUT", "DELETE", "PATCH"):
        method = "OTHER"
    record.msg = '%s - "%s %s HTTP/%s" %d'
    record.args = ("-", method, "-", "-", status)
    record.exc_info = record.exc_text = record.stack_info = None
    return True


def _server(record: logging.LogRecord) -> bool:
    # An unhandled exception can contain the entire upstream request.
    if record.exc_info:
        error = record.exc_info[1]
        record.msg = "Server exception: %s"
        record.args = (type(error).__name__,)
        record.exc_info = record.exc_text = record.stack_info = None
        record.__dict__.pop("color_message", None)
    return True


def configure() -> None:
    logging.getLogger("uvicorn.access").addFilter(_access)
    logging.getLogger("uvicorn.error").addFilter(_server)
    # A parent logger filter would miss records from child loggers. Stop
    # propagation at each transport boundary, including HTTP/2 headers.
    for name in ("httpx2", "httpcore2", "hpack", "h2"):
        logger = logging.getLogger(name)
        logger.propagate = False
        if not logger.handlers:
            logger.addHandler(logging.NullHandler())


def log_fallback(operation: str, error: Exception, *, warn: bool = False) -> None:
    """Use a fixed operation name. Never include request data or exception text."""
    level = logging.WARNING if warn else logging.DEBUG
    logging.getLogger("yw").log(level, "fallback %s cause=%s", operation, type(error).__name__)
