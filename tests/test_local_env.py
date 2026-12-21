#!/usr/bin/env python3
import importlib.util
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "eda_fixer_local_env", root / "scripts" / "local_env.py"
)
module = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(module)

with tempfile.TemporaryDirectory() as temporary:
    directory = Path(temporary)
    marker = directory / "must-not-exist"
    env_path = directory / ".env.local"
    env_path.write_text(
        "# local model keys\n"
        + "export TEST_SHELL_KEY='$(touch {})`touch {}`'\n".format(
            marker, marker
        )
        + 'TEST_DOUBLE_KEY="a\\\\b\\"c"\n'
        + "TEST_INLINE_KEY=abc # comment\n"
        + "TEST_HASH_KEY=abc#def\n"
        + "TEST_QUOTE_KEY='a'\"'\"'b'\n"
        + "TEST_ESCAPE_KEY='a'\\''b'\n"
        + "TEST_BAD_QUOTE='unterminated\n"
        + "BAD KEY=ignored\n"
        + "PATH=/evil\n"
        + "TEST_EXISTING_KEY=from-file\n",
        encoding="utf-8",
    )
    environment = {
        "PATH": "safe-path",
        "TEST_EXISTING_KEY": "from-process",
    }
    loaded = module.load_local_env(env_path, environment)
    expected = {
        "TEST_SHELL_KEY",
        "TEST_DOUBLE_KEY",
        "TEST_INLINE_KEY",
        "TEST_HASH_KEY",
        "TEST_QUOTE_KEY",
        "TEST_ESCAPE_KEY",
    }
    assert set(loaded) == expected, loaded
    assert environment["TEST_SHELL_KEY"] == (
        f"$(touch {marker})`touch {marker}`"
    )
    assert environment["TEST_DOUBLE_KEY"] == 'a\\b"c'
    assert environment["TEST_INLINE_KEY"] == "abc"
    assert environment["TEST_HASH_KEY"] == "abc#def"
    assert environment["TEST_QUOTE_KEY"] == "a'b"
    assert environment["TEST_ESCAPE_KEY"] == "a'b"
    assert environment["PATH"] == "safe-path"
    assert environment["TEST_EXISTING_KEY"] == "from-process"
    assert not marker.exists(), "local env value was executed"

    override_loaded = module.load_local_env(
        env_path,
        environment,
        override=True,
    )
    assert "TEST_EXISTING_KEY" in override_loaded
    assert environment["TEST_EXISTING_KEY"] == "from-file"
    assert environment["PATH"] == "safe-path"
    assert module.load_local_env(directory / "missing.env", {}) == ()

print("local env loader tests passed")
