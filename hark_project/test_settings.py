"""Test settings: inherit everything, but use an in-memory SQLite DB.

Lets the test suite and migration checks run without a Postgres server. Tests
never hit the network, Redis, S3, OpenRouter, or ElevenLabs.
"""

from hark_project.settings import *  # noqa: F401,F403

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

# Run RQ jobs synchronously / never need a real broker in tests.
for _queue in RQ_QUEUES.values():  # noqa: F405
    _queue["ASYNC"] = False
