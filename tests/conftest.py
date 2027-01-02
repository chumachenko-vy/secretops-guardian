import asyncio

import pytest


@pytest.fixture(scope="session")
def temporal_loop():
    """Один сервер Temporal на весь запуск тестів."""
    from tests.test_workflows import temporal

    with asyncio.Runner() as runner:
        loop = runner.get_loop()
        server = temporal()
        client = loop.run_until_complete(server.__aenter__())
        yield loop, client
        loop.run_until_complete(server.__aexit__(None, None, None))
