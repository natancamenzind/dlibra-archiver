"""Use the OS certificate store so institutional TLS chains verify like curl/browsers."""

from __future__ import annotations

import truststore

truststore.inject_into_ssl()
