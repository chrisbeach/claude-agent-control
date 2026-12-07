"""find_claude, which the probe and desktop/agent-control-window each keep a copy of: they run standalone (the probe
piped over SSH, the window helper installed on its own), so neither can import the other. The copies are held the
same here, and each is run against a fake home and root."""
import ast
import glob
import importlib.machinery
import importlib.util
import os
import pathlib

import pytest

from agent_control import probe

REPO = pathlib.Path(__file__).resolve().parents[2]
WINDOW = REPO / "desktop" / "agent-control-window"


def load_window():
    loader = importlib.machinery.SourceFileLoader("agent_control_window", str(WINDOW))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def definitions(path):
    """The source of find_claude and the value of CLAUDE_CANDIDATES in one file."""
    text = path.read_text()
    tree = ast.parse(text)
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "find_claude")
    assign = next(n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "CLAUDE_CANDIDATES")
    return ast.get_source_segment(text, function), ast.literal_eval(assign.value)


def test_the_probe_and_the_window_helper_look_for_claude_the_same_way():
    assert definitions(pathlib.Path(probe.__file__)) == definitions(WINDOW)


@pytest.fixture(params=["probe", "window"])
def finder(request, tmp_path, monkeypatch):
    """(find_claude, root): every path it looks at is under `root`, home is root/home/alice, PATH holds no claude."""
    module = probe if request.param == "probe" else load_window()
    real_glob = glob.glob
    monkeypatch.setattr(glob, "glob", lambda pattern: real_glob(pattern if pattern.startswith(str(tmp_path)) else str(tmp_path) + pattern))
    monkeypatch.setenv("HOME", str(tmp_path / "home" / "alice"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.delenv("CLAUDE_BIN", raising=False)
    return module.find_claude, tmp_path


def install(root, candidate, executable=True):
    path = pathlib.Path(os.path.expanduser(candidate)) if candidate.startswith("~") else root / candidate.lstrip("/")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n")
    path.chmod(0o755 if executable else 0o644)
    return str(path)


def test_each_place_is_tried_in_order(finder):
    find_claude, root = finder
    assert find_claude() is None
    installed = [install(root, c.replace("*", "v20.0.0")) for c in reversed(probe.CLAUDE_CANDIDATES)][::-1]
    for path in installed:  # each found while it is there, the next one once it is gone
        assert find_claude() == path
        os.remove(path)
    assert find_claude() is None


def test_nvm_newest_node_first_and_only_what_can_be_run(finder):
    find_claude, root = finder
    for version in ("v9.11.2", "v22.9.1", "v22.11.0"):
        install(root, f"~/.nvm/versions/node/{version}/bin/claude")
    newest = install(root, "~/.nvm/versions/node/v23.0.0/bin/claude", executable=False)
    assert find_claude().endswith("/v22.11.0/bin/claude")
    os.chmod(newest, 0o755)
    assert find_claude() == newest


def test_claude_bin_then_path_come_before_any_place(finder, monkeypatch):
    find_claude, root = finder
    install(root, "~/.local/bin/claude")
    on_path = install(root, "/bin/claude")
    assert find_claude() == on_path
    monkeypatch.setenv("CLAUDE_BIN", "/somewhere/claude")
    assert find_claude() == "/somewhere/claude"
