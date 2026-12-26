import subprocess

import pytest

from tools.ci.gate import findings


def test_incomplete_scan_fails(tmp_path):
    build = subprocess.CompletedProcess([], 0, b'{"reason":"compiler-artifact"}\n')
    tool = subprocess.CompletedProcess([], 0, b'{}')
    with pytest.raises(ValueError):
        findings(tmp_path, build, tool)
    build.stdout += b'{"reason":"build-finished","success":true}'
    for tool.returncode, tool.stdout in ((2, b'{}'), (0, b'{"crates":')):
        with pytest.raises(ValueError):
            findings(tmp_path, build, tool)
    tool.returncode = 1
    tool.stdout = b'{"crates":[{"manifest_path":"Cargo.toml","unused":["no_use"]}]}'
    assert findings(tmp_path, build, tool) == {("cargo-machete", "Cargo.toml", "no_use")}
