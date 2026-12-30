"""Network guard for the test suite: a test cannot reach a network by accident.

The guard replaces the Python-level entry points of `socket` (connect, connect_ex, sendto, sendmsg,
getaddrinfo, gethostbyname, gethostbyname_ex, gethostbyaddr, create_connection, getnameinfo), and `bind` with a
name, which would ask DNS. It is on from the import of `conftest.py`. Allowed: AF_INET with an
IPv4 literal (a `str`) in 127.0.0.0/8, and a socket file that this very test has made and named in
`SOCKET_FILES`; no call opens more. Everything else raises `NetworkBlocked`, a
`BaseException` so that no `except Exception` / `except OSError` in the code under test swallows it. The guard
imports nothing from moss, so no change in `src` can break it.

Known open, the guard does not stop them:
- `_socket`, `socket.SocketType`, `ctypes` and other programs (`subprocess`, `os.system`, ...). `reach_around` in
  test_netguard finds them, but only in the test files it covers (`_STACK`), and by name, not through a variable.
- A proxy that listens on 127.0.0.1 and forwards.
"""

import contextlib
import ipaddress
import socket
from collections.abc import Callable, Iterator
from typing import Any

SOCKET_FILES: set[str] = set()  # empty again after every test
LOOPBACK = ipaddress.IPv4Network("127.0.0.0/8")


class NetworkBlocked(BaseException):  # noqa: N818 - a BaseException on purpose, see the module docstring
    """A test tried to reach a network address the guard does not allow."""


# name -> (owner, attribute)
GUARDED: dict[str, tuple[Any, str]] = {
    "socket.connect": (socket.socket, "connect"),
    "socket.connect_ex": (socket.socket, "connect_ex"),
    "socket.sendto": (socket.socket, "sendto"),
    "socket.sendmsg": (socket.socket, "sendmsg"),
    "socket.bind": (socket.socket, "bind"),
    "getaddrinfo": (socket, "getaddrinfo"),
    "gethostbyname": (socket, "gethostbyname"),
    "gethostbyname_ex": (socket, "gethostbyname_ex"),
    "gethostbyaddr": (socket, "gethostbyaddr"),
    "create_connection": (socket, "create_connection"),
    "getnameinfo": (socket, "getnameinfo"),
}

# what each guarded attribute was before the guard (the real functions)
ORIGINALS: dict[str, Callable[..., Any]] = {name: getattr(owner, attr) for name, (owner, attr) in GUARDED.items()}
_PRISTINE: dict[str, Callable[..., Any]] = dict(ORIGINALS)

_ENABLED = [True]
_WRAPPERS: dict[str, Callable[..., Any]] = {}


def _host_ok(host: object) -> bool:
    if not isinstance(host, str):
        return False
    try:
        addr = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return addr in LOOPBACK


def _addr_ok(addr: object) -> bool:
    if not isinstance(addr, tuple) or len(addr) != 2:
        return False
    host, port = addr
    return isinstance(port, int) and not isinstance(port, bool) and _host_ok(host)


def _is_number(host: object) -> bool:
    try:
        return isinstance(host, str) and (host == "" or bool(ipaddress.ip_address(host)))
    except ValueError:
        return False


def _block(name: str) -> NetworkBlocked:
    return NetworkBlocked(f"test tried to reach the network ({name})")


def _make(name: str) -> Callable[..., Any]:
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if _ENABLED[0]:
            _check(name, args, kwargs)
        return ORIGINALS[name](*args, **kwargs)

    wrapper.__name__ = f"guarded_{name.replace('.', '_')}"
    return wrapper


def _check(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
    if name in ("socket.connect", "socket.connect_ex"):
        sock = args[0]
        addr = args[1] if len(args) > 1 else kwargs.get("address")
        if sock.family == socket.AF_UNIX and addr in SOCKET_FILES:
            return
        if sock.family != socket.AF_INET or not _addr_ok(addr):
            raise _block(name)
    elif name == "socket.sendto":
        sock = args[0]
        addr = kwargs["address"] if "address" in kwargs else (args[-1] if len(args) > 2 else None)
        if sock.family != socket.AF_INET or not _addr_ok(addr):
            raise _block(name)
    elif name == "socket.sendmsg":
        sock = args[0]
        addr = kwargs.get("address", args[4] if len(args) > 4 else None)
        if addr is None:
            if sock.family != socket.AF_INET:
                raise _block(name)
        elif sock.family != socket.AF_INET or not _addr_ok(addr):
            raise _block(name)
    elif name == "socket.bind":  # sends nothing, but a name would be looked up
        sock = args[0]
        addr = args[1] if len(args) > 1 else None
        internet = sock.family in (socket.AF_INET, socket.AF_INET6)
        if internet and not (isinstance(addr, tuple) and addr and _is_number(addr[0])):
            raise _block(name)
    elif name in ("create_connection", "getnameinfo"):
        addr = args[0] if args else kwargs.get("address", kwargs.get("sockaddr"))
        if not _addr_ok(addr):
            raise _block(name)
    else:  # getaddrinfo, gethostbyname, gethostbyname_ex, gethostbyaddr: first argument is the host
        host = args[0] if args else kwargs.get("host", kwargs.get("hostname", kwargs.get("ip_address")))
        if not _host_ok(host):
            raise _block(name)


def install() -> None:
    for name, (owner, attr) in GUARDED.items():
        wrapper = _WRAPPERS.setdefault(name, _make(name))
        if getattr(owner, attr) is not wrapper:
            setattr(owner, attr, wrapper)


def uninstall() -> None:
    for name, (owner, attr) in GUARDED.items():
        setattr(owner, attr, _PRISTINE[name])


def check_state() -> None:
    """Called after every test. Repairs the guard first, then reports what was wrong."""
    problems: list[str] = []
    for name, (owner, attr) in GUARDED.items():
        if getattr(owner, attr) is not _WRAPPERS.get(name):
            problems.append(f"guard not installed: {name}")
        if ORIGINALS.get(name) is not _PRISTINE[name]:
            problems.append(f"ORIGINALS changed: {name}")
    if not _ENABLED[0]:
        problems.append("guard switched off")
    ORIGINALS.update(_PRISTINE)
    _ENABLED[0] = True
    SOCKET_FILES.clear()
    install()
    if problems:
        raise AssertionError("; ".join(problems))


@contextlib.contextmanager
def disabled(recorder: Callable[[str, tuple[Any, ...], dict[str, Any]], Any]) -> Iterator[None]:
    """Guard off, and every guarded call goes to `recorder(name, args, kwargs)` instead of the network."""

    def stub_for(name: str) -> Callable[..., Any]:
        def stub(*args: Any, **kwargs: Any) -> Any:
            return recorder(name, args, kwargs)

        return stub

    ORIGINALS.update({name: stub_for(name) for name in GUARDED})
    _ENABLED[0] = False
    try:
        yield
    finally:
        _ENABLED[0] = True
        ORIGINALS.update(_PRISTINE)
