"""Travaux lourds hors de la boucle principale, en nombre limité pour ne pas saturer la mémoire."""

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any

# PDFium n'accepte pas deux appels simultanés : un seul à la fois par processus, sous peine d'arrêt brutal.
_PDF = ThreadPoolExecutor(1, thread_name_prefix="pdf")
# Argon2 réserve environ 64 Mo par calcul.
_PASSWORDS = ThreadPoolExecutor(4, thread_name_prefix="motdepasse")


async def _run(pool: ThreadPoolExecutor, func: Callable, *args: Any, **kwargs: Any) -> Any:
    return await asyncio.get_running_loop().run_in_executor(pool, partial(func, *args, **kwargs))


async def pdf_thread(func: Callable, *args: Any, **kwargs: Any) -> Any:
    return await _run(_PDF, func, *args, **kwargs)


async def password_thread(func: Callable, *args: Any) -> Any:
    return await _run(_PASSWORDS, func, *args)
