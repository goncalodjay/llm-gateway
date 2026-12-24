import pytest

from tests.support.api import Api
from tests.support.gateway import Gateway


@pytest.fixture
async def stopped(tmp_path):
    gateway = Gateway(tmp_path, "http://127.0.0.1:1")
    yield gateway
    await gateway.stop()


@pytest.fixture
def api(stopped, agent):
    return Api(stopped, agent)
