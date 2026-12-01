"""Logging setup that keeps private data out of logged exceptions.

Exception *messages* routinely quote the data being processed: PostgreSQL
includes the failing row, validators include their input, parsers include the
bytes they choked on. So every logged exception, from any logger (including the
web server's own), is rewritten to keep what is needed to find the fault —
exception types, database error codes, and file/line frames — and drop the
messages.
"""

import logging
import re
import traceback

# Imported before the levels are set below: at import, the SDK applies its own
# OPENAI_LOG setting, which would otherwise override them later.
import openai  # noqa: F401

from app.config import Settings

_SQLSTATE = re.compile(r"[0-9A-Z]{5}")
# These libraries log whole requests and responses at DEBUG, which would include
# users' documents and questions. APP_LOG_LEVEL=DEBUG does not apply to them.
_PAYLOAD_LOGGERS = ("openai", "httpcore")


def _describe(exc: BaseException) -> str:
    kind = type(exc)
    name = kind.__qualname__
    if kind.__module__ != "builtins":
        name = f"{kind.__module__}.{name}"
    # SQLAlchemy keeps the driver error in .orig; the code is safe to log.
    for source in (exc, getattr(exc, "orig", None)):
        code = getattr(source, "sqlstate", None)
        if isinstance(code, str) and _SQLSTATE.fullmatch(code):
            return f"{name} (sqlstate={code})"
    return name


def format_exception_without_messages(
    exc: BaseException, _seen: set[int] | None = None
) -> str:
    seen = _seen if _seen is not None else set()
    seen.add(id(exc))
    parts: list[str] = []

    earlier = exc.__cause__
    if earlier is None and not exc.__suppress_context__:
        earlier = exc.__context__
    if earlier is not None and id(earlier) not in seen:
        parts.append(format_exception_without_messages(earlier, seen))
        parts.append("\nWhich led to:\n")

    parts.append("Traceback (most recent call last):\n")
    parts.extend(traceback.format_tb(exc.__traceback__))
    parts.append(f"{_describe(exc)}: [message omitted]")

    for member in getattr(exc, "exceptions", ()):  # exception groups
        if isinstance(member, BaseException) and id(member) not in seen:
            nested = format_exception_without_messages(member, seen)
            parts.append("\n  Group member:\n  " + nested.replace("\n", "\n  "))

    return "".join(parts)


def _install_safe_record_factory() -> None:
    previous = logging.getLogRecordFactory()
    if getattr(previous, "_omits_exception_messages", False):
        return

    def factory(*args, **kwargs) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        if record.exc_info and record.exc_info[1] is not None:
            # Formatters print exc_text as is when exc_info is unset.
            record.exc_text = format_exception_without_messages(record.exc_info[1])
            record.exc_info = None
        return record

    factory._omits_exception_messages = True
    logging.setLogRecordFactory(factory)


def root_level(settings: Settings) -> int:
    return logging.getLevelNamesMapping()[settings.log_level]


def configure_logging(settings: Settings) -> None:
    _install_safe_record_factory()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    for name in _PAYLOAD_LOGGERS:
        logging.getLogger(name).setLevel(max(logging.INFO, root_level(settings)))
