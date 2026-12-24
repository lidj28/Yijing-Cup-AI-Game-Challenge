"""Bounded, pre-send-only recovery for the development machine's loopback client."""
from http.client import HTTPConnection
from threading import Lock
import time


class LocalDialer:
    def __init__(self, recover=False, io_timeout=10):
        self.recover = recover
        self.io_timeout = io_timeout
        self.lock = Lock()
        self.connections = 0
        self.retries = 0
        self.longest = 0.0

    def connect(self, port):
        start = time.perf_counter()
        timeout = 0.2 if self.recover else self.io_timeout
        limit = 3 if self.recover else 1
        for attempt in range(limit):
            conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
            try:
                conn.connect()
            except TimeoutError:
                conn.close()
                if attempt + 1 == limit:
                    raise
                continue
            except OSError:
                conn.close()
                raise
            # No request has been written. The caller alone sends one message
            # and receives one reply. There is no retry after handing it off.
            conn.sock.settimeout(self.io_timeout)
            elapsed = (time.perf_counter() - start) * 1000
            with self.lock:
                self.connections += 1
                self.retries += attempt
                self.longest = max(self.longest, elapsed)
            return conn

    def summary(self):
        with self.lock:
            return dict(connect_recovery=self.recover, connections=self.connections,
                        connect_retries=self.retries, max_connect_ms=round(self.longest, 3))
