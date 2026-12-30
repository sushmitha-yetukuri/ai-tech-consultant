import asyncio
import random
import time

_last = 0.0
_lock = asyncio.Lock()

async def paced_call(fn):
    global _last
    for attempt in range(5):
        async with _lock:
            await asyncio.sleep(max(0, 0.5 - (time.monotonic() - _last)))
            _last = time.monotonic()
        try:
            return await fn()
        except Exception as exc:
            if getattr(exc, "code", None) not in (429, 503) or attempt == 4:
                raise
            await asyncio.sleep(min(30, 2 ** attempt) + random.uniform(0, 1))
