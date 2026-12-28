"""Un vrai `app.worker` dans son processus, avec une fausse IA et des échéances courtes (test_deux_lecteurs)."""

import asyncio
import sys
from datetime import timedelta

from app import worker
from app.services import queue
from tests.fakes import PAGE_DE, FakeExtractor


class Slow(FakeExtractor):
    async def extract(self, *args, **kwargs):
        with open(sys.argv[1], "a", encoding="utf-8") as f:  # le test sait ainsi qu'une lecture commence
            f.write("x")
        await asyncio.sleep(0.6)
        return await super().extract(*args, **kwargs)


if __name__ == "__main__":
    queue.LEASE, queue.RENEW_EVERY = timedelta(seconds=6), 2
    worker.build_extractor = lambda *_: Slow([PAGE_DE])
    asyncio.run(worker.main())
