"""Request-scoped aggregate metrics. Never collect SQL text, parameters or evidence."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import json
import logging
from time import perf_counter

from sqlalchemy import event
from sqlalchemy.engine import Engine

from app.config import settings

_current = ContextVar("analysis_metrics", default=None)
logger = logging.getLogger("tracemind.performance")


@contextmanager
def profile(operation):
    if not settings.performance_metrics:
        yield
        return
    metrics = {"operation": operation, "seconds": Counter(), "sql_count": Counter()}
    token = _current.set(metrics)
    start = perf_counter()
    try:
        yield
    finally:
        metrics["total_seconds"] = perf_counter() - start
        _current.reset(token)
        logger.info("performance %s", json.dumps(metrics))


@contextmanager
def stage(name):
    metrics = _current.get()
    if metrics is None:
        yield
        return
    start = perf_counter()
    try:
        yield
    finally:
        metrics["seconds"][name] += perf_counter() - start


def timed(name):
    def decorate(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            metrics = _current.get()
            if metrics is None:
                return func(*args, **kwargs)
            start = perf_counter()
            try:
                return func(*args, **kwargs)
            finally:
                metrics["seconds"][name] += perf_counter() - start
        return wrapper
    return decorate


if settings.performance_metrics:
    @event.listens_for(Engine, "before_cursor_execute")
    def start_sql(conn, cursor, statement, parameters, context, executemany):
        if _current.get() is not None:
            context._tm_start = perf_counter()

    @event.listens_for(Engine, "after_cursor_execute")
    def finish_sql(conn, cursor, statement, parameters, context, executemany):
        metrics = _current.get()
        if metrics is not None and hasattr(context, "_tm_start"):
            kind = "read" if context.compiled and getattr(context.compiled.statement, "is_select", False) else "other"
            metrics["sql_count"][kind] += 1
            metrics["seconds"]["sql_" + kind] += perf_counter() - context._tm_start
