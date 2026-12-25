# Releasing

This project is published to PyPI as `mft` using `maturin` + GitHub Actions.

## One-time setup

- Create a PyPI token and add it as a GitHub Actions secret named `PYPI_API_TOKEN`.

## Cut a release

1. Pick the version. While on 0.x, a breaking change or a new feature bumps the minor version
   and fixes alone bump the patch version.
2. Open a `chore(release): X.Y.Z` PR. It bumps `version` in `Cargo.toml` and commits the
   refreshed `Cargo.lock` (`cargo check` updates it; CI and the `make` targets build with
   `--locked`). In `CHANGELOG.md` it adds a `## [X.Y.Z] - YYYY-MM-DD` heading directly under
   `## [Unreleased]`, which stays as an empty heading for the next pull request. The new section
   becomes the GitHub release's notes, and CI fails the PR without it. If the release needs a
   new `mft` crate, release that first and point the dependency at the crates.io version.
3. Merge it when the `macos` jobs have passed on its last commit, or
   `scripts/build_macos_wheel.sh` has on Omer's Mac when GitHub had no Mac for them. The other
   wheels are published without waiting for a Mac, and a version cannot be replaced.

The merge runs `.github/workflows/auto-tag.yml`. It sees a `Cargo.toml` version with no tag,
pushes the `vX.Y.Z` tag on the merge commit, and starts `.github/workflows/ci.yml` on that tag
with `gh workflow run --ref vX.Y.Z` (a tag pushed with `GITHUB_TOKEN` doesn't trigger workflows,
but a dispatch does). Once
every Linux and Windows wheel job (abi3 for CPython 3.10+, and `cp314t` for free-threaded 3.14, on
Linux glibc/musl x86_64 + aarch64 and Windows) and the sdist build pass, its `release` job
creates the GitHub release, with the wheels and the sdist attached and the version's
`CHANGELOG.md` section as its notes, then publishes the wheels to PyPI with `uv publish`. It also
creates the missing release of any earlier `v` tag, with its notes but no files. The macOS
universal2 wheels then join the GitHub release and go to PyPI, together with the sdist. If the
version has no notes in `CHANGELOG.md`, auto-tag fails without tagging it; merging a PR that adds
them runs it again.

Pushing a `vX.Y.Z` tag by hand still runs `ci.yml` directly; auto-tag then skips that version
because the tag exists. To retry a failed release, re-run the failed jobs of its run.

## When GitHub has no Mac

GitHub sometimes has no Mac for a job. It cancels the job after 15 minutes, with no steps and no
logs. The release goes out without the macOS wheels and without the sdist on PyPI, and its run
ends as failed. Until they follow, `pip install` on a Mac installs the version before.
PyPI refuses new files for a release that is older than 14 days, so do not leave it.

1. Re-run the failed jobs of the run. If there is still no Mac, try again after one hour and
   after four.
2. If those runs got no Mac either, build the wheels on Omer's Mac. This builds, tests and
   publishes them:

   ```sh
   (
     set -e
     export VERSION=vX.Y.Z
     git clone --depth 1 --branch "$VERSION" https://github.com/omerbenamram/pymft-rs "/tmp/pymft-rs-$VERSION"
     cd "/tmp/pymft-rs-$VERSION"
     scripts/build_macos_wheel.sh 3.10
     scripts/build_macos_wheel.sh 3.14t
     gh release upload "$VERSION" dist/*.whl
     gh workflow run publish-macos.yml --ref "$VERSION"
   )
   ```

   `scripts/build_macos_wheel.sh` is what CI runs. A wheel reaches `dist/` only when its tests
   have passed. `publish-macos.yml` publishes the macOS wheels and the sdist of the GitHub
   release to PyPI.
