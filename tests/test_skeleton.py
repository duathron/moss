import moss


def test_version() -> None:
    assert moss.__version__ == "0.0.0"


def test_every_test_has_timeout(pytestconfig) -> None:  # noqa: ANN001
    assert pytestconfig.getini("timeout") == "30"
