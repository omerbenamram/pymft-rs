#!/bin/bash
# Builds the macOS wheel for Python $1 (3.10 or 3.14t), checks it, tests it and puts it in dist/.
#
# ci.yml runs this on GitHub's Macs. RELEASING.md says when to run it on another Mac. It needs
# Apple silicon, rustup and uv, which fetches a Python that is not installed.
set -euo pipefail

# The shell of the caller must not change what is built. An empty RUSTFLAGS also makes cargo
# pass over the flags of its config files.
unset MACOSX_DEPLOYMENT_TARGET
export RUSTFLAGS=

python=$1
rustup target add aarch64-apple-darwin x86_64-apple-darwin

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
uv venv --python "$python" "$work/venv"

# universal2 cross-compiles the x86_64 half. PyO3 needs the version (and the trailing 't', see
# linux-cross in ci.yml) since it cannot run that interpreter. build.rs checks both halves
# against MFT_EXPECT_PYTHON. The target is one of maturin's own, not of rustc.
PYO3_CROSS_PYTHON_VERSION=$python MFT_EXPECT_PYTHON=$python \
    uvx maturin@1.15.0 build --release --locked -o "$work/dist" \
    --interpreter "$work/venv/bin/python" --target universal2-apple-darwin

"$work/venv/bin/python" scripts/check_wheel_abi.py "$python" "$work/dist"
uv pip install --python "$work/venv" pytest "$work"/dist/*.whl
"$work/venv/bin/python" -m pytest

mkdir -p dist
mv "$work"/dist/*.whl dist/
