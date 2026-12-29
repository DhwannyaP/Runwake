import socket
import pytest
import runwake as rw

@pytest.mark.parametrize("mode,verdict,reason", [("good", "pass", "both expected"), ("wrong", "failure", "units")])
def test_owned_service(mode, verdict, reason):
    c = rw.config()
    source = (rw.ROOT / "demo.py").read_bytes().replace(b'MODE = "good"', f'MODE = "{mode}"'.encode())
    r = rw.run(c, source)
    assert (r["verdict"], reason in r["detail"]) == (verdict, True)
    with socket.socket() as probe:
        if not hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind(("127.0.0.1", c["port"]))


def test_occupied_port_is_left_alone():
    c = rw.config()
    with socket.socket() as owner:
        owner.bind(("127.0.0.1", c["port"]))
        owner.listen()
        r = rw.run(c, (rw.ROOT / "demo.py").read_bytes())
        assert (r["verdict"], r["detail"]) == ("infrastructure", "port conflict")
        assert owner.getsockname()[1] == c["port"]
