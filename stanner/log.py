import logging
import sys
from logging.handlers import RotatingFileHandler

from . import config
from .http import redact

BODY_LIMIT = 500


class Redacting(logging.Formatter):
    def format(self, record):
        return redact(super().format(record))


def reason(error: Exception) -> str:
    text = f"{type(error).__name__}: {error}"
    body = getattr(getattr(error, "response", None), "text", "")
    if body:
        text += f" | response: {' '.join(body.split())[:BODY_LIMIT]}"
    return text


def _crash(kind, error, trace):
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, error, trace)
    else:
        logging.getLogger("stanner").critical("stopped by an unhandled error: %s", reason(error),
                                              exc_info=(kind, error, trace))


def setup(name: str):
    logger = logging.getLogger("stanner")
    if logger.handlers:
        return
    logger.setLevel(logging.INFO)
    formatter = Redacting("%(asctime)s %(levelname)s %(name)s: %(message)s")
    handlers, problem = [logging.StreamHandler()], None
    try:
        folder = config.DATA_DIR / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        handlers.append(RotatingFileHandler(folder / f"{name}.log", maxBytes=2_000_000, backupCount=5,
                                            encoding="utf-8"))
    except OSError as e:
        problem = e
    for handler in handlers:
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    if problem:
        logger.warning("no log file, logging to the console only: %s", reason(problem))
    sys.excepthook = _crash
