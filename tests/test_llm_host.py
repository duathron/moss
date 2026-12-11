"""Host guard of the LLM adapter (plan rows H1-H8): only private IPv4 literals, nothing else."""

import ipaddress

import pytest

from moss import llm
from moss.llm import ALLOWED_NETS, Endpoint, LlmConfigError, parse_url

H1_OK = [
    ("http://127.0.0.1", "127.0.0.1", 11434),
    ("http://127.0.0.1:11434", "127.0.0.1", 11434),
    ("http://127.0.0.1/", "127.0.0.1", 11434),
    ("http://127.0.0.1:11434/", "127.0.0.1", 11434),
    ("http://127.255.255.254", "127.255.255.254", 11434),
    ("http://10.0.0.1", "10.0.0.1", 11434),
    ("http://10.255.255.255:1", "10.255.255.255", 1),
    ("http://172.16.0.1", "172.16.0.1", 11434),
    ("http://172.31.255.255", "172.31.255.255", 11434),
    ("http://192.168.0.1", "192.168.0.1", 11434),
    ("http://192.168.255.255:65535", "192.168.255.255", 65535),
]


@pytest.mark.parametrize(("url", "host", "port"), H1_OK)
def test_h1_accepted(url: str, host: str, port: int) -> None:
    assert parse_url(url) == Endpoint(host, port)


H2 = [
    "172.15.255.255",
    "172.32.0.0",
    "192.167.255.255",
    "192.169.0.0",
    "11.0.0.0",
    "9.255.255.255",
    "126.255.255.255",
    "128.0.0.0",
    "100.64.0.1",
    "169.254.1.1",
    "0.0.0.0",  # noqa: S104 - the guard must refuse it
    "255.255.255.255",
    "8.8.8.8",
    "192.0.2.1",
]


@pytest.mark.parametrize("host", H2)
def test_h2_outside_the_allowed_nets(host: str) -> None:
    with pytest.raises(LlmConfigError):
        parse_url(f"http://{host}")


H3 = [
    "http://[::1]",
    "http://[::]",
    "http://[::ffff:8.8.8.8]",
    "http://[::ffff:127.0.0.1]",
    "http://[fc00::1]",
    "http://[fd00::1]",
    "http://[fe80::1]",
    "http://[fe80::1%25eth0]",
    "http://[2001:db8::1]",
    "http://[::1]:11434",
    "::1",
]


@pytest.mark.parametrize("url", H3)
def test_h3_no_ipv6(url: str) -> None:
    with pytest.raises(LlmConfigError):
        parse_url(url)


H4 = [
    "https://127.0.0.1",
    "HTTP://127.0.0.1",
    "Http://127.0.0.1",
    "ftp://127.0.0.1",
    "127.0.0.1",
    "//127.0.0.1",
    "http:127.0.0.1",
    "http://",
    "",
    "http://127.0.0.1:",
    "http://127.0.0.1:0",
    "http://127.0.0.1:65536",
    "http://127.0.0.1:-1",
    "http://127.0.0.1:+80",
    "http://127.0.0.1: 80",
    "http://127.0.0.1:0080",
    "http://127.0.0.1:١١٤٣٤",
    "http://127.0.0.1:80a",
    "http://127.0.0.1:123456",
]


@pytest.mark.parametrize("url", H4)
def test_h4_form(url: str) -> None:
    with pytest.raises(LlmConfigError):
        parse_url(url)


H5 = [
    "http://localhost",
    "http://api.anthropic.com",
    "http://127.0.0.1.evil.example",
    "http://127.0.0.1@evil.example",
    "http://user:pw@127.0.0.1",
    "http://@127.0.0.1",
    "http://127.0.0.1/x",
    "http://127.0.0.1//",
    "http://127.0.0.1?x",
    "http://127.0.0.1#x",
    "http://127.0.0.1;x",
    "http://127.0.0.1\\@evil",
    "http://2130706433",
    "http://0x7f.1",
    "http://0x7f000001",
    "http://127.1",
    "http://127.0.1",
    "http://0177.0.0.1",
    "http://127.000.000.001",
    "http://１２７.0.0.1",
    "http://１２７．０．０．１",
    " http://127.0.0.1",
    "\thttp://127.0.0.1",
    "\x00http://127.0.0.1",
    "\nhttp://127.0.0.1",
    "http://127.0.0.1 ",
    "http://127.0.0.1\t",
    "http://127.0.0.1\x00",
    "http://127.0.0.1\n",
    "http://127.0.0.1\r\n",
    "http://127. 0.0.1",
    "http://127.0.0.1:114\n34",
    "http://127.0.0.1/\n",
]


@pytest.mark.parametrize("url", H5)
def test_h5_tricks(url: str) -> None:
    with pytest.raises(LlmConfigError):
        parse_url(url)


@pytest.mark.parametrize(
    ("host", "port"),
    [
        ("8.8.8.8", 80),
        ("::1", 80),
        ("localhost", 80),
        ("127.0.0.1", 0),
        ("127.0.0.1", 65536),
        ("127.0.0.1", True),
        ("127.0.0.1", "80"),
        ("127.0.0.1", 80.0),
        (b"127.0.0.1", 80),
        ("127.1", 80),
        ("127.000.000.001", 80),
        (" 127.0.0.1", 80),
        (None, 80),
    ],
)
def test_h6_endpoint_constructor_checks(host: object, port: object) -> None:
    with pytest.raises(LlmConfigError):
        Endpoint(host, port)  # type: ignore[arg-type]


def test_h6_valid_endpoint_and_frozen() -> None:
    ep = Endpoint("127.0.0.1", 80)
    assert (ep.host, ep.port) == ("127.0.0.1", 80)
    with pytest.raises(AttributeError):
        ep.host = "8.8.8.8"  # type: ignore[misc]


@pytest.mark.parametrize("bad", H2[:3] + [u for u in H3[:3]] + H5[:3])
def test_h7_message_carries_no_input(bad: str) -> None:
    for value in (f"http://{bad}", bad, "http://user:Geheim123@127.0.0.1", "http://user:Geheim123@8.8.8.8"):
        try:
            parse_url(value)
        except LlmConfigError as exc:
            for text in (str(exc), repr(exc)):
                assert "Geheim123" not in text
                assert bad not in text
                assert "127.0.0.1" not in text
                assert "8.8.8.8" not in text
            assert exc.args == (llm.CONFIG_ERROR_MESSAGE,)


def test_h7_every_h2_to_h5_case_gives_the_fixed_message() -> None:
    cases = [f"http://{h}" for h in H2] + H3 + H4 + H5
    seen = set()
    for value in cases:
        with pytest.raises(LlmConfigError) as info:
            parse_url(value)
        seen.add((str(info.value), repr(info.value)))
        assert info.value.args == (llm.CONFIG_ERROR_MESSAGE,)
    assert len(seen) == 1
    assert len(cases) > 60


def test_h8_allowed_nets_pinned() -> None:
    assert ALLOWED_NETS == (
        ipaddress.IPv4Network("127.0.0.0/8"),
        ipaddress.IPv4Network("10.0.0.0/8"),
        ipaddress.IPv4Network("172.16.0.0/12"),
        ipaddress.IPv4Network("192.168.0.0/16"),
    )
    assert all(type(n) is ipaddress.IPv4Network for n in ALLOWED_NETS)
