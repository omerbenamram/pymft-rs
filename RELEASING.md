# Releasing

This project is published to PyPI as `mft` using `maturin` + GitHub Actions.

## One-time setup

- Create a PyPI token and add it as a GitHub Actions secret named `PYPI_API_TOKEN`.

## Cut a release

1. Pick the version. While on 0.x, a breaking change or a new feature bumps the minor version
   and fixes alone bump the patch version. A release that moves to a new minor version of the
   `mft` crate bumps the minor version too: the crate's changes reach what the parser returns.
2. Open a `chore(release): X.Y.Z` PR. It bumps `version` in `Cargo.toml` and commits the
   refreshed `Cargo.lock` (`cargo check` updates it; CI and the `make` targets build with
   `--locked`). In `CHANGELOG.md` it adds a `## [X.Y.Z] - YYYY-MM-DD` heading directly under
   `## [Unreleased]`, which stays as an empty heading for the next pull request. The new section
   becomes the GitHub release's notes, and CI fails the PR without it. If the release needs a
   new `mft` crate, release that first and point the dependency at the crates.io version.
3. Merge it when its CI run has passed on its last commit. Only the run of a release builds the
   wheels of every platform. When GitHub had no Mac for the `macos` job,
   `scripts/build_macos_wheels.sh` on Omer's Mac stands in for it. A macOS failure after the merge
   keeps the version off PyPI, but its tag is spent.

The merge runs `.github/workflows/auto-tag.yml`. It sees a `Cargo.toml` version with no tag,
pushes the `vX.Y.Z` tag on the merge commit, and starts `.github/workflows/ci.yml` on that tag
with `gh workflow run --ref vX.Y.Z` (a tag pushed with `GITHUB_TOKEN` doesn't trigger workflows,
but a dispatch does). Once every wheel job but the macOS one (abi3 for CPython 3.10+, and
`cp314t` for free-threaded 3.14, on
Linux glibc/musl x86_64 + aarch64 and Windows) and the sdist build pass, its `release` job
creates the GitHub release, with those files attached and the version's `CHANGELOG.md` section as
its notes. It also creates the missing release of any earlier `v` tag, with its notes but no
files. The macOS universal2 wheels then join the GitHub release, and `publish.yml` publishes the
files to PyPI with `uv publish`. It publishes the files that the run built, and not their copies
on the GitHub release, which anyone who can write to the repository can replace. If the version
has no notes in `CHANGELOG.md`, auto-tag fails without tagging it; merging a PR that adds them
runs it again.

PyPI gets a version all at once. A version that is there without its macOS wheels breaks
projects with a lock file: `uv lock` and Poetry take the newest version whatever files it has,
and an install from that lock file then fails on a Mac.

Pushing a `vX.Y.Z` tag by hand still runs `ci.yml` directly; auto-tag then skips that version
because the tag exists. To retry a failed release, re-run the failed jobs of its run.

## When GitHub has no Mac

GitHub sometimes has no Mac for a job. The job stays in the queue, and in the end GitHub cancels
it, with no steps and no logs. The GitHub release then has every file but the macOS wheels, PyPI
has nothing of the version, and the run ends as failed.

1. Re-run the failed jobs of the run. If the `macos` job is still in the queue after an hour,
   cancel the run first.
2. If that run got no Mac either, build the wheels on Omer's Mac and add them to the GitHub
   release. Ask Omer before this step and the next: they use his Mac, and they publish wheels
   that GitHub did not build.

   ```sh
   (
     set -e
     TAG=vX.Y.Z
     git clone --depth 1 --branch "$TAG" https://github.com/omerbenamram/pymft-rs "/tmp/pymft-rs-$TAG"
     cd "/tmp/pymft-rs-$TAG"
     scripts/build_macos_wheels.sh
     gh release upload "$TAG" dist/*.whl
   )
   ```

   `scripts/build_macos_wheels.sh` is what CI runs. A wheel reaches `dist/` only when its tests
   have passed.
3. Publish the release to PyPI: `gh workflow run publish.yml --ref vX.Y.Z`. Started by hand,
   `publish.yml` has built nothing itself, so it publishes the files of the GitHub release, which
   anyone who can write to the repository can replace. So look first:
   `gh release view vX.Y.Z --json assets --jq '.assets[] | "\(.createdAt) \(.name)"'` gives the
   time of each upload, and only the two macOS wheels may be newer than the `release` job of the
   run. `publish.yml` refuses a release that lacks a file, and skips a file that PyPI already
   has. Afterwards leave the failed run as it is: a re-run would build other macOS wheels than
   the ones on PyPI, and its `publish` job would fail on them.

If `publish.yml` itself fails on the tag, fix it on `master` and publish from there:
`gh workflow run publish.yml -f tag=vX.Y.Z`. It publishes like a run on the tag, so it needs the
same go-ahead.
