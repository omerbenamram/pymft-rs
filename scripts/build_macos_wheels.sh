#!/bin/bash
# Builds the macOS wheels: one for Python 3.10 and later (abi3) and one for free-threaded 3.14,
# or only those for the versions given. Each wheel is checked and tested, and then put in dist/.
#
# ci.yml runs this on GitHub's Mac. RELEASING.md says when to run it on another Mac. It needs
# Apple silicon, rustup and uv. It updates the stable Rust toolchain, and uv fetches a Python
# that is not installed.
set -euo pipefail

# The shell of the caller must not change what is built. An empty RUSTFLAGS also makes cargo
# pass over the flags of its config files.
unset MACOSX_DEPLOYMENT_TARGET
export RUSTFLAGS= RUSTUP_TOOLCHAIN=stable
rustup toolchain install stable --no-self-update --target aarch64-apple-darwin,x86_64-apple-darwin

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

[ $# -gt 0 ] || set -- 3.10 3.14t
for python in "$@"; do
    uv venv --python "$python" "$work/venv-$python"

    # universal2 cross-compiles the x86_64 half. PyO3 needs the version (and the trailing 't', see
    # linux-cross in ci.yml) since it cannot run that interpreter. build.rs checks both halves
    # against MFT_EXPECT_PYTHON. The target is one of maturin's own, not of rustc. The version of
    # maturin is `maturin-version` in ci.yml: change the two together.
    PYO3_CROSS_PYTHON_VERSION=$python MFT_EXPECT_PYTHON=$python \
        uvx maturin@1.15.0 build --release --locked -o "$work/dist-$python" \
        --interpreter "$work/venv-$python/bin/python" --target universal2-apple-darwin

    "$work/venv-$python/bin/python" scripts/check_wheel_abi.py "$python" "$work/dist-$python"
    uv pip install --python "$work/venv-$python" pytest "$work/dist-$python"/*.whl
    "$work/venv-$python/bin/python" -m pytest

    mkdir -p dist
    mv "$work/dist-$python"/*.whl dist/
done
