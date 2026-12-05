"""`dk deps check`: every outbound adapter runs its port's contract suite (contracts.py)."""

from pathlib import Path

import pytest

from devkit_core.cli import main
from tests.conftest import PACKAGE, Writer
from tests.test_deps import MODULES, add_module

PORT = """\
from typing import Protocol


class WeatherPort(Protocol):
    async def get(self) -> str: ...
"""
ADAPTER = (
    f"from {PACKAGE}.modules.weather.ports.outbound import WeatherPort\n\n\n"
    "class WeatherHttp(WeatherPort):\n    pass\n"
)
FAKE = (
    f"from {PACKAGE}.modules.weather.ports.outbound import WeatherPort\n\n\n"
    "class FakeWeather(WeatherPort):\n    pass\n"
)
CONTRACT = """\
from tests.outbound import ContractSuite


class WeatherContract(ContractSuite):
    pass
"""
TEST_CONTRACT = f"""\
from {PACKAGE}.modules.weather.adapters.http import WeatherHttp
from tests.modules.weather.contract import WeatherContract
from tests.modules.weather.fakes import FakeWeather


class TestFake(WeatherContract):
    implementation = FakeWeather


class TestHttp(WeatherContract):
    implementation = WeatherHttp
"""
TESTS = "python/tests/modules/weather"


@pytest.fixture
def integration(repo: Path, put: Writer) -> Path:
    """An integration whose adapter and fake both run the contract suite."""
    add_module(put, "weather", {"ports/outbound.py": PORT, "adapters/http.py": ADAPTER})
    put(f"{TESTS}/fakes.py", FAKE)
    put(f"{TESTS}/contract.py", CONTRACT)
    put(f"{TESTS}/test_contract.py", TEST_CONTRACT)
    return repo


def check(root: Path, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    code = main(["deps", "check", "--root", str(root)])
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def test_every_implementation_run_passes(
    integration: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert check(integration, capsys) == (
        0,
        "deps: 1 module(s), every depends_on matches the imports\n",
    )


def test_an_adapter_no_test_runs_fails_with_the_fix(
    integration: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put(
        f"{TESTS}/test_contract.py", TEST_CONTRACT.split("\n\nclass TestHttp", maxsplit=1)[0] + "\n"
    )
    code, out = check(integration, capsys)
    assert code == 1
    assert out == (
        f"{MODULES}/weather/adapters/http.py:4: WeatherHttp implements weather's WeatherPort but "
        "no test runs its contract suite: add a class to tests/modules/weather/test_contract.py "
        "that subclasses the suite in tests/modules/weather/contract.py, with implementation = "
        "WeatherHttp and a port fixture\n"
    )


def test_no_suite_at_all_fails(
    integration: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put(f"{TESTS}/contract.py", "class WeatherContract:\n    pass\n")  # not a ContractSuite
    code, out = check(integration, capsys)
    assert code == 1
    assert out == (
        f"{TESTS}/contract.py: no ContractSuite subclass for WeatherPort; FakeWeather, WeatherHttp "
        "implement it\n"
    )


def test_a_test_naming_another_implementation_does_not_count(
    integration: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put(f"{TESTS}/test_contract.py", TEST_CONTRACT.replace("= WeatherHttp", "= FakeWeather"))
    code, out = check(integration, capsys)
    assert code == 1
    assert "WeatherHttp implements weather's WeatherPort" in out


@pytest.mark.parametrize(
    "adapter",
    [
        "class WeatherHttp:\n    pass\n",  # structural: invisible
        "import typing\n\n\nclass WeatherHttp(typing.Any):\n    pass\n",  # not a port
    ],
    ids=["structural", "other-base"],
)
def test_classes_that_do_not_subclass_the_port_are_not_checked(
    repo: Path, put: Writer, capsys: pytest.CaptureFixture[str], adapter: str
) -> None:
    add_module(put, "weather", {"ports/outbound.py": PORT, "adapters/http.py": adapter})
    assert check(repo, capsys)[0] == 0


def test_a_module_without_an_outbound_port_passes(
    repo: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    add_module(put, "hello", {"adapters/rest.py": "X = 1\n"})
    assert check(repo, capsys)[0] == 0


def test_a_typing_protocol_port_counts(
    integration: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    put(
        f"{MODULES}/weather/ports/outbound.py",
        PORT.replace("from typing import Protocol\n", "import typing\n").replace(
            "(Protocol)", "(typing.Protocol)"
        ),
    )
    put(f"{TESTS}/test_contract.py", "")
    code, out = check(integration, capsys)
    assert code == 1
    assert out.count("no test runs its contract suite") == 2


def test_a_missing_contract_file_is_no_suite(
    integration: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (integration / TESTS / "contract.py").unlink()
    code, out = check(integration, capsys)
    assert code == 1
    assert "contract.py: no ContractSuite subclass for WeatherPort" in out


def test_other_test_classes_and_statements_are_ignored(
    integration: Path, put: Writer, capsys: pytest.CaptureFixture[str]
) -> None:
    extra = (
        "\n\nclass TestOther:\n    implementation = 1\n"
        '\n\nclass TestMore(WeatherContract):\n    """Doc."""\n'
    )
    put(f"{TESTS}/test_contract.py", TEST_CONTRACT + extra)
    assert check(integration, capsys)[0] == 0
