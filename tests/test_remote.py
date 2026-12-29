"""Tests for conda_exec.remote and running scripts from URLs."""

from __future__ import annotations

import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from conda.exceptions import OfflineError
from requests import ConnectionError as RequestsConnectionError
from requests import Response

from conda_exec.exceptions import RemoteScriptError
from conda_exec.execute import execute_run
from conda_exec.remote import download_script

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from collections.abc import Callable

URL = "https://example.com/hello.py"
PYTHON = Path(sys.executable).as_posix()
CONDA_SCRIPT = f"""\
# /// conda-script
# channels = ["conda-forge"]
# entrypoint = "'{PYTHON}' ${{SCRIPT}} ${{CACHE}}"
# /// end-conda-script
import sys
print(sys.argv[1])
"""


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Factory that sets the response for all downloads."""

    def set_response(
        content: str = "",
        status: int = 200,
        content_type: str = "text/plain",
        redirect: str | None = None,
        error: Exception | None = None,
    ) -> None:
        def get(url: str, **kwargs: object) -> Response:
            if error:
                raise error
            hops = []
            for hop_url in (url, redirect) if redirect else (url,):
                hop = Response()
                hop.url = hop_url
                hop.status_code = status
                hop.headers["Content-Type"] = content_type
                hop.raw = BytesIO(content.encode())
                hops.append(hop)
            hops[-1].history = hops[:-1]
            return hops[-1]

        monkeypatch.setattr(
            "conda_exec.remote.get_session",
            lambda url: SimpleNamespace(proxies={}, get=get),
        )

    return set_response


@pytest.mark.parametrize(
    ("url", "name"),
    [
        (URL, "hello.py"),
        ("HTTPS://example.com/a/b.R?token=x/y.py#L1", "b.R"),
        ("https://example.com/my%20script.py", "my_20script.py"),
        ("https://example.com/a\\..\\b.py", "a_.._b.py"),
        ("https://example.com/..", "script"),
        ("https://example.com", "script"),
    ],
    ids=["plain", "query", "space", "backslash", "dots", "no-path"],
)
def test_download_script(
    serve: Callable[..., None], tmp_path: Path, url: str, name: str
):
    serve("print('ä')\n", redirect="https://cdn.example.com/1")
    path = download_script(url, tmp_path)
    assert path == tmp_path / name
    assert path.read_text(encoding="utf-8") == "print('ä')\n"


@pytest.mark.parametrize(
    ("url", "response", "message"),
    [
        ("http://example.com/a.py", {}, "only https"),
        ("https://[x/a.py", {}, "ValueError"),
        (URL, {"error": RequestsConnectionError(f"{URL}?secret")}, "ConnectionError"),
        (URL, {"error": OfflineError(f"{URL}?secret")}, "OfflineError"),
        (URL, {"status": 404}, "404"),
        (URL, {"redirect": "http://example.com/a.py?secret"}, "without https"),
        (URL, {"content_type": "text/html; charset=utf-8"}, "web page"),
        (URL, {"content": "x" * 11}, "too large"),
    ],
    ids=[
        "http",
        "invalid",
        "connection",
        "offline",
        "status",
        "redirect",
        "html",
        "size",
    ],
)
def test_download_script_errors(
    serve: Callable[..., None],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    url: str,
    response: dict,
    message: str,
):
    monkeypatch.setattr("conda_exec.remote.MAX_SCRIPT_SIZE", 10)
    serve(**response)
    with pytest.raises(RemoteScriptError, match=message) as exc:
        download_script(f"{url}?secret", tmp_path)
    assert "secret" not in str(exc.value)
    assert list(tmp_path.iterdir()) == []


def test_run_python_script_from_url(
    parser: ArgumentParser,
    serve: Callable[..., None],
    capfd: pytest.CaptureFixture,
):
    serve("import sys\nprint(*sys.argv, sep='\\n')\nsys.exit(3)\n")
    assert execute_run(parser.parse_args([URL, "x y"])) == 3
    path, arg = capfd.readouterr().out.splitlines()
    assert (Path(path).name, arg) == ("hello.py", "x y")
    assert not Path(path).parent.exists()


@pytest.mark.usefixtures("exec_home", "solver_calls")
def test_conda_script_from_url_keeps_its_cache_folder(
    parser: ArgumentParser,
    serve: Callable[..., None],
    capfd: pytest.CaptureFixture,
):
    serve(CONDA_SCRIPT)
    outputs = []
    for url in (URL, URL, f"{URL}?v=2"):
        assert execute_run(parser.parse_args(["--script", url])) == 0
        outputs.append(capfd.readouterr().out)
    assert outputs[0] == outputs[1] != outputs[2]


def test_download_error_is_reported(
    parser: ArgumentParser,
    serve: Callable[..., None],
    capsys: pytest.CaptureFixture,
):
    serve(content_type="text/html")
    assert execute_run(parser.parse_args([URL])) == 1
    assert "use the link to the raw file" in capsys.readouterr().err
