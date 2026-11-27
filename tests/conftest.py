import pytest
from django.contrib.auth import get_user_model

from tests.flaky_backend import FlakyBackend


@pytest.fixture(autouse=True)
def _clean_redis(request):
    """Integration tests share Redis DB 15; clear rate-limit keys around each test."""
    if "integration" not in str(request.node.fspath):
        yield
        return
    from newsletter.redis_client import get_redis

    client = get_redis()
    for key in client.scan_iter("rl:*"):
        client.delete(key)
    yield
    for key in client.scan_iter("rl:*"):
        client.delete(key)


@pytest.fixture
def staff_client(client, db):
    user = get_user_model().objects.create_user(
        username="staff@example.com", email="staff@example.com", password="pw", is_staff=True
    )
    client.force_login(user)
    client.user = user
    return client


@pytest.fixture
def flaky_mail(settings):
    settings.EMAIL_BACKEND = "tests.flaky_backend.FlakyBackend"
    FlakyBackend.reset()
    yield FlakyBackend
    FlakyBackend.reset()
