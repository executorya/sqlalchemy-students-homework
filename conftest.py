import pytest

import cache


class FakeRedis:
    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def setex(self, key, seconds, value):
        self.values[key] = value
        return True

    def delete(self, key):
        self.values.pop(key, None)
        return 1

    def incr(self, key):
        new_value = int(self.values.get(key, "0")) + 1
        self.values[key] = str(new_value)
        return new_value


@pytest.fixture(autouse=True)
def fake_redis(monkeypatch):
    instance = FakeRedis()
    monkeypatch.setattr(cache, "client", instance)
    yield instance
