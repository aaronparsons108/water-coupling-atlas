"""Starting the app: a port that is taken is reported, not a traceback."""

from __future__ import annotations

import socket

from water_coupling_atlas.__main__ import port_free


def test_a_taken_port_is_not_free():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        assert not port_free("127.0.0.1", port)
    assert port_free("127.0.0.1", port)
