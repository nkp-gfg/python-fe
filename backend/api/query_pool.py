"""Process-wide thread pool for running independent database reads in parallel.

Route handlers fan out MongoDB/PostgreSQL reads here instead of creating a
ThreadPoolExecutor per request, so the number of query threads stays fixed no
matter how many requests are in flight. Work submitted here must not submit
more work to this pool and wait on it, or it can deadlock when the pool is full.
"""

import os
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

MAX_WORKERS = max(1, int(os.getenv("DB_QUERY_WORKERS", "8")))

_executor = ThreadPoolExecutor(
    max_workers=MAX_WORKERS, thread_name_prefix="db-query")


def submit(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Future:
    return _executor.submit(fn, *args, **kwargs)
