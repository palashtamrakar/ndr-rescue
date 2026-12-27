"""A total time limit for one call to the TMS. httpx limits each piece of an answer, so an answer that drips in line by
line could hold a customer for minutes."""

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import httpcore
import httpx

_now = threading.local()


@contextmanager
def ends_at(when: float) -> Iterator[None]:
    """Every wait for the network in this block, in this thread, ends at this moment of time.monotonic()."""
    _now.ends = when
    try:
        yield
    finally:
        _now.ends = None


def _left(timeout: float | None, late: type[Exception]) -> float | None:
    ends = getattr(_now, "ends", None)
    if ends is None:
        return timeout
    left = ends - time.monotonic()
    if left <= 0:
        raise late("the call took too long")
    return left if timeout is None else min(timeout, left)


class _Stream(httpcore.NetworkStream):
    def __init__(self, inner: httpcore.NetworkStream):
        self.inner = inner

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self.inner.read(max_bytes, _left(timeout, httpcore.ReadTimeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self.inner.write(buffer, _left(timeout, httpcore.WriteTimeout))

    def start_tls(self, ssl_context, server_hostname=None, timeout=None) -> httpcore.NetworkStream:
        return _Stream(self.inner.start_tls(ssl_context, server_hostname, _left(timeout, httpcore.ConnectTimeout)))

    def get_extra_info(self, info: str):
        return self.inner.get_extra_info(info)

    def close(self) -> None:
        self.inner.close()


class _Backend(httpcore.SyncBackend):
    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        timeout = _left(timeout, httpcore.ConnectTimeout)
        return _Stream(super().connect_tcp(host, port, timeout, local_address, socket_options))


class Transport(httpx.HTTPTransport):
    """httpx's own transport, with our limit around each wait. No retries: see client.py."""

    def __init__(self) -> None:
        super().__init__(retries=0)
        self._pool.close()
        self._pool = httpcore.ConnectionPool(
            ssl_context=httpx.create_ssl_context(),
            max_connections=100,
            max_keepalive_connections=20,
            keepalive_expiry=5.0,
            retries=0,
            network_backend=_Backend(),
        )
