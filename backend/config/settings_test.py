"""Test-specific settings for BarberOS backend.

Uses SQLite in-memory to avoid needing PostgreSQL during testing.
All other settings are inherited from config.settings.
"""

from config.settings import *

# Tenant header hints are intentionally DEBUG-gated in product code. Keep direct
# settings-module usage in local/dev mode; pytest-specific tests that exercise
# header hints also use override_settings(DEBUG=True).
DEBUG = True

# Override database to use SQLite regardless of environment variables.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    }
}
