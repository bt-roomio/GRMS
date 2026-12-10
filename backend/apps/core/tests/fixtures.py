import functools
from collections.abc import Awaitable, Callable

import pytest
from channels.db import database_sync_to_async


def db_fixture[T](func: Callable[..., T]) -> Callable[..., Awaitable[T]]:
    """A pytest fixture for async tests that runs a sync ORM function in a worker thread.

    The fixture is a native `async def`, so pytest-asyncio awaits it. Stacking `@pytest.fixture`
    on `@database_sync_to_async` gives pytest a plain function that returns a coroutine: pytest 8.4
    warns about it and pytest 9 rejects it.
    """

    @pytest.fixture
    @functools.wraps(func)
    async def fixture(*args, **kwargs) -> T:
        return await database_sync_to_async(func)(*args, **kwargs)

    return fixture
