"""Network guard for the test suite: a test cannot reach a network by accident.

The guard replaces the Python-level entry points of `socket` (connect, connect_ex, sendto, sendmsg,
getaddrinfo, gethostbyname, gethostbyname_ex, gethostbyaddr, create_connection). Allowed: AF_INET with an
IPv4 literal (a `str`) in 127.0.0.0/8 or an address freed with `allow`. Everything else raises
`NetworkBlocked`, a `BaseException` so that no `except Exception` / `except OSError` in the code under test
swallows it. Limit: `_socket.socket` (C type) and subprocesses bypass the guard (scanned in test_netguard).
"""

import contextlib
import ipaddress
import socket
from collections.abc import Callable, Iterator
from typing import Any

from moss.llm import Endpoint, parse_url

LOOPBACK = ipaddress.IPv4Network("127.0.0.0/8")


class NetworkBlocked(BaseException):  # noqa: N818 - a BaseException on purpose, see the module docstring
    """A test tried to reach a network address the guard does not allow."""


# name -> (owner, attribute)
GUARDED: dict[str, tuple[Any, str]] = {
    "socket.connect": (socket.socket, "connect"),
    "socket.connect_ex": (socket.socket, "connect_ex"),
    "socket.sendto": (socket.socket, "sendto"),
    "socket.sendmsg": (socket.socket, "sendmsg"),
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

_ALLOWED: list[str] = []
_ENABLED = [True]
_WRAPPERS: dict[str, Callable[..., Any]] = {}


def _host_ok(host: object) -> bool:
    if not isinstance(host, str):
        return False
    try:
        addr = ipaddress.IPv4Address(host)
    except ValueError:
        return False
    return addr in LOOPBACK or host in _ALLOWED


def _addr_ok(addr: object) -> bool:
    if not isinstance(addr, tuple) or len(addr) != 2:
        return False
    host, port = addr
    return isinstance(port, int) and not isinstance(port, bool) and _host_ok(host)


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
    if _ALLOWED:
        problems.append("allow() left an address open")
    if not _ENABLED[0]:
        problems.append("guard switched off")
    ORIGINALS.update(_PRISTINE)
    _ALLOWED.clear()
    _ENABLED[0] = True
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


@contextlib.contextmanager
def allow(addr: tuple[str, int]) -> Iterator[None]:
    """Free exactly this IPv4 host (any port) inside the block. Only addresses `Endpoint` accepts."""
    endpoint = Endpoint(*addr)
    _ALLOWED.append(endpoint.host)
    try:
        yield
    finally:
        _ALLOWED.remove(endpoint.host)


def allow_from_env(value: str | None) -> contextlib.AbstractContextManager[None]:
    """Parse only (no connection). Empty or None frees nothing; a bad or public URL raises LlmConfigError."""
    if not value:
        return contextlib.nullcontext()
    endpoint = parse_url(value)
    return allow((endpoint.host, endpoint.port))
