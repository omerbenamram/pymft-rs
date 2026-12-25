# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.12.0] - 2026-12-25

This version of the package is built on version 0.12.0 of the `mft` crate. Install it with `python -m pip install mft==0.12.0`.

`PyMftParser` now opens an `$MFT` whose start is wiped or overwritten, when an intact record is in its first 4 MiB. Version 0.11.0 raised `RuntimeError` when the first 64 KiB had none, so nothing of such a file could be read.

The Python API is the same as in version 0.11.0. On 34 `$MFT` files, about 790 MB together, `entries_json()`, `entries_csv()` and `entries_bodyfile()` return the same output as version 0.11.0.

### Changed

- Built on [mft 0.12.0](https://github.com/omerbenamram/mft/releases/tag/v0.12.0) (it was 0.11.0). mft no longer depends on `itertools`, `rand` or `serde_json`, so `Cargo.lock` lists 88 packages in place of 97.

### Fixed

- `PyMftParser` opens an `$MFT` whose start is wiped or overwritten, when an intact record is in its first 4 MiB. The parser takes the record size from the first intact record. It looked for one in the first 64 KiB only, and then raised `RuntimeError`: "could not determine MFT entry size" for a zeroed start, and "Bad signature" for other bytes. The records of the damaged part read as such records do anywhere in a file. A zeroed record gives no entry. For a record of other bytes `entries()` raises `RuntimeError` ("Bad signature") and goes on with the next record, so pass `skip_errors=True` to read such a file in a `for` loop. The `full_path` of an entry whose directories are zeroed starts with `[Orphaned]`, and with `[Unknown]` when they are overwritten.
- An attribute with a data run that starts before the first cluster of the volume is an error, as an attribute with any other malformed run list is. `attribute_content` raises `RuntimeError` ("Failed to decode data runs"), and `entries_json()` leaves the attribute out and names the error in the entry's `errors`. When the attribute is the `$DATA` of the file, `file_size` and the `FileSize` column of `entries_csv()` are 0. `entries_bodyfile()` and `data_streams()` take the size from the header of the attribute, and give it as before. `data_runs()` returned such a run with an `lcn_offset` near 2^64. The offset of the first run is now read as signed, as the Linux driver reads it: the run bytes `11 01 ff` gave cluster 255, and now mean cluster -1.

## [0.11.0] - 2026-12-05

This release adds bodyfile output and `$DATA` stream export, makes parsers and iterators safe to
share between threads, and moves to mft 0.11.0, which fixes several wrong paths, timestamps and
directory listings.

### Added

- `mft.__version__`.
- `repr()` of a `PyMftParser`, `PyMftEntry` or `PyMftAttribute` says what it holds.
- `PyMftEntry` objects are equal, and hash alike, when they have the same number, record bytes and
  path. Two reads of one entry were different dictionary keys.
- `PyMftParser.entries_bodyfile()` yields Sleuth Kit bodyfile lines, as `mft_dump -o bodyfile`
  and `fls -m` write them, for timelining with `mactime`. On the sample MFT the output is
  byte-for-byte the same as `mft_dump`'s.
- `PyMftParser.data_streams(entry_id)` returns a file's `$DATA` streams as `PyMftDataStream`s
  (name, size, the record it is stored in, and the content of resident ones), including streams
  stored in extension records, so resident files and alternate data streams such as
  `Zone.Identifier` can be exported, as `mft_dump --extract-resident-streams` does. An extension
  record has none when its base record lists it (they are the base record's), and its own when
  the base record doesn't, as `mft_dump` decides.

### Changed

- Built on mft 0.11.0 (it was 0.9.2). mft no longer depends on `winstructs` or `chrono`, so
  neither is compiled into the wheels. These fixes of mft 0.11.0 change what the parser returns:
  - A name that the host would read as an absolute path (`/etc` on Unix, `C:x` or `\x` on
    Windows) no longer replaces the directories above it in `full_path`. The name is written
    without its leading separator, and such a name in the root directory comes after `.`
    (`.\etc`).
  - A file with a timestamp past the year 9999 keeps its name, path and other timestamps. Such a
    timestamp reads as `9999-12-30T22:00:00.9999999Z` in JSON and CSV, and as
    `datetime(9999, 12, 30, 22, 0, 0, 999999, tzinfo=timezone.utc)` from a getter. Each one
    gives a `UserWarning` with the raw value, so with `-W error` its entry is not returned.
  - A directory's `$INDEX_ROOT` entries no longer stop at the first one that references MFT
    entry 0, so `index_entries` of a small root directory lists every name.
- Built on pyo3-file 0.19.0 (it was 0.18.0). A file-like object whose `read(n)` returns more
  than `n` bytes fails with an `OSError` that says so (`read(65536) returned 65546 bytes`).
- **Breaking:** `PyMftParser` is no longer an `Iterator` to `isinstance`: its `__next__`, which
  only raised `NotImplementedError`, is gone. `next(parser)` raises `TypeError`. Iterating over
  the parser works as before: use `for entry in parser`, `iter(parser)` or `parser.entries()`.

### Fixed

- A parser over a file-like object seeks before every read of the object. Entries read in
  order are fetched 64 KiB at a time. Moving the object's position between calls (a `seek` or `read` of your own, or a
  second parser over the same object) made the parser return other records under the wrong
  `entry_id`. One file object is still not safe to use from
  two threads at once, through two parsers or otherwise: a seek and its read are two calls.
- `PyMftEntry.file_size` is the size `entries_csv()` gives. It was 0 for a file whose `$DATA` is in
  an extension record, and the size of a named stream when one came before the unnamed stream.
  Building the first entry whose `$ATTRIBUTE_LIST` is non-resident or fails to parse reads the
  whole MFT once, to find such files' other records.
- Threads can share an iterator (`entries()`, `entries_json()`, `entries_csv()`, `attributes()`,
  `PyMftAttributeX20.entries()`): each item goes to one of them. A second thread calling `next()`
  got `RuntimeError: Already borrowed`.
- A file-like object whose `read` or `seek` calls back into the parser or iterator that is reading
  it gets a `RuntimeError`. The parser waited for itself forever.
- `PyMftParser` takes `os.PathLike` (`pathlib.Path`) and `bytes` paths, and paths that aren't
  UTF-8. It raises a `TypeError` that says what it takes for anything else, and for a file opened
  in text mode, which gave `OSError: buffer size must be at least 4 bytes`.
- The `UserWarning`s for what the parser notices but reads anyway (a record whose fixup values
  don't match) are sent once the parser is unlocked. A `warnings` hook that used the parser never
  returned. A filter that turns them into errors (`-W error`) now makes the call raise, where the
  error was dropped. The entry that warned is then not returned.
- `get_entry()` raises `IndexError` for any integer that is out of range, as documented. One that
  doesn't fit in 64 bits raised `OverflowError`.
- The stubs declare the classes' attributes as read-only properties, which they are.
- Removed the PyPy classifier: no PyPy wheels are built or tested.

## [0.10.1] - 2026-11-03

### Fixed

- Built on mft 0.9.2: a file whose parent directory's record was reused for another file now has
  the path `[Orphaned]\<name>`, instead of a path through the record's new file (or
  `[Unknown]\<name>` when that file isn't a directory). Deleted files in a deleted directory keep
  that directory's path.

## [0.10.0] - 2026-10-29

### Added

- `PyMftParser(..., skip_errors=True)` skips the entries and attributes that fail to parse, with
  a `RuntimeWarning` for each one, as pyevtx 0.14.0 does. `warnings` filters can count or log
  them, or turn them back into errors.

### Changed

- **Breaking:** iterating over `entries()`, `entries_json()`, `entries_csv()` or
  `PyMftEntry.attributes()` raises the `RuntimeError` or `OSError` of an entry or attribute that
  fails to parse, instead of yielding it in its place. The iterator steps past it first, so
  `next()` can go on. A loop that skipped the yielded errors can pass `skip_errors=True` instead.
  Failing to read the file raises either way. The stubs' `__next__` types no longer include the
  errors.
- Built on mft 0.9.1. It resolves `full_path` with 56–66% less work on large MFTs, and on a
  corrupt MFT whose parent references loop, `full_path` no longer depends on the order entries
  are read in.

## [0.9.0] - 2026-10-29

### Added

- `PyMftParser.get_entry(entry_id)` reads one entry by number, with its `full_path`. It returns
  `None` for a record that is all zeroes (an entry `entries()` skips) and raises `IndexError`
  for a negative number or one past the last entry.
- `$VOLUME_NAME`, `$VOLUME_INFORMATION` and `$REPARSE_POINT` have their own content classes:
  `PyMftAttributeX60` (`name`), `PyMftAttributeX70` (`major_version`, `minor_version`, `flags`)
  and `PyMftAttributeXC0` (the tag and its name, a third-party tag's GUID, and the decoded
  target of symlinks, junctions and mount points, app execution aliases and WSL symlinks; other
  tags keep their tag-specific `data`).
- `PyMftAttribute.raw_value` is a resident attribute's value as stored in the record (`None`
  for non-resident attributes), whatever its content class.
- `PyMftEntry` has `lsn` (the $LogFile sequence number), `is_allocated`, `is_dir` and
  `valid_fixup`.
- Flags are also available as integers: `PyMftEntry.flags_value`,
  `PyMftAttribute.data_flags_value`, `PyMftAttributeX10.file_flags_value` and
  `PyMftAttributeX30.flags_value`.
- `PyMftAttributeNonResident` has the attribute's sizes (`allocated_length`, `file_size`,
  `valid_data_length`, `total_allocated`), the VCN range it covers and `unit_compression_size`.
- `PyMftAttributeX20Entry` has the extension record that holds each attribute
  (`segment_entry_id`, `segment_entry_sequence`).
- `$SECURITY_DESCRIPTOR`, `$EA_INFORMATION` and `$EA` have their own content classes:
  `PyMftAttributeX50` (revision, `control` flags, `owner` and `group` SIDs, and the `sacl` and
  `dacl` as `PyMftAcl` objects whose `entries()` are `PyMftAce` objects), `PyMftAttributeXD0`
  (`packed_ea_size`, `need_ea_count`, `unpacked_ea_size`) and `PyMftAttributeXE0`, whose
  `entries()` are `PyMftEaEntry` objects with the name, flags and value. WSL's `$LXUID`,
  `$LXGID`, `$LXMOD` and `$LXDEV` and code integrity's `$CI.CATALOGHINT` are decoded, and other
  values keep their `data`.
- `PyMftAttributeX90.view_entries()` lists the entries in the root of a view index, as
  `PyMftViewIndexEntry` objects: `$Secure:$SDH` and `$SII`, `$Extend\$Quota:$O` and `$Q`,
  `$Extend\$ObjId:$O` and `$Extend\$Reparse:$R` are decoded, and other indexes keep their
  `key` and `data`.

### Changed

- Built on mft 0.9.0.
- **Breaking:** `attribute_content` of `$VOLUME_NAME`, `$VOLUME_INFORMATION` and
  `$REPARSE_POINT` is now `PyMftAttributeX60`, `PyMftAttributeX70` or `PyMftAttributeXC0`
  instead of `PyMftAttributeOther`. The raw value is in the new `PyMftAttribute.raw_value`.
  The `data` of an undecoded reparse point is the bytes after its 8-byte header (and a
  third-party tag's GUID). A value too short to parse is still `PyMftAttributeOther`.
- **Breaking:** the same goes for `$SECURITY_DESCRIPTOR`, `$EA_INFORMATION` and `$EA`, which
  are now `PyMftAttributeX50`, `PyMftAttributeXD0` and `PyMftAttributeXE0`.
- A `PyMftParser` can be iterated any number of times, and `number_of_entries()` works after
  iterating. Before, a second `entries()`, `entries_json()` or `entries_csv()` raised
  `RuntimeError: PyMftParser can only be used once`. Iterators share the parser, including its
  cache of directory paths, and each has its own position. Threads can share a parser too.

## [0.8.0] - 2026-10-27

### Added

- Non-resident attributes expose their data runs: `attribute_content` returns a
  `PyMftAttributeNonResident` whose `data_runs()` lists `PyMftDataRun` objects (`lcn_offset`,
  `lcn_length`, `is_sparse`). Ported from #12 by @uckelman-sf.
- `PyMftAttributeX90` (`$INDEX_ROOT`) exposes `relative_offset_to_index_node`,
  `index_node_length`, `index_node_allocation_length`, `is_large_index`, and `index_entries()`,
  a list of `PyMftIndexEntry` objects with the referenced entry and its `$FILE_NAME` copy
  (`fname_info`). Ported from #12.

### Changed

- **Breaking:** `attribute_content` of a non-resident attribute is now a
  `PyMftAttributeNonResident` instead of `None`.
- **Breaking:** `PyMftEntry.full_path` uses `\` separators on every platform (Linux and macOS
  builds used `/`), replacing #13 by @uckelman-sf.
- **Breaking:** require Python 3.10 or newer (the abi3 floor is now `abi3-py310`, matching `evtx`).
- Build on mft 0.8.0. It parses attributes without copying the record, which makes
  `entries_json()`/`entries_csv()` and attribute access faster.
- `entries_json()` and `entries_csv()` follow mft 0.8.0's output: timestamps keep NTFS's 100ns
  resolution (7 fractional digits), `$VOLUME_NAME`/`$VOLUME_INFORMATION`/`$REPARSE_POINT` are
  parsed in JSON instead of hex, and CSV paths use `\` and gain `StandardInfoLastMftModified` and
  `FileNameLastMftModified` columns at the end. See mft's CHANGELOG for the full list.
- Update to PyO3 0.30.1 and pyo3-file 0.18.0, and move the crate to the Rust 2024 edition.
- Build free-threaded CPython 3.14 (`cp314t`) wheels alongside the abi3 wheels, and add musllinux
  wheels for x86_64 and aarch64. The module declares `gil_used = false`.
- Parser, entry and iterator classes are no longer `unsendable`, so they can be passed between
  threads instead of raising when touched from a thread other than the one that created them.
- Classes now report `mft` as their `__module__` (was `builtins`).
- `PyMftEntry.attributes()` parses only attribute headers; content is parsed when `attribute_content` is read. An attribute whose content fails to parse is now listed, and the error is raised from `attribute_content` (it used to replace the whole attribute with an exception).
- `PyMftAttributeX20Entry` and `PyMftX20EntriesIter` are now exported from the module.
- Replace the `Any`-typed stub with precise types, verified in CI with `mypy.stubtest`.
- Fold wheel building and PyPI publishing into a single CI workflow (publishes on `v*` tags with
  `uv publish`), and verify each wheel's ABI tag before upload.

### Fixed

- Fix `PyMftEntry.hard_link_count` and `base_entry_sequence`, which were always 0.
- Format flags as `A | B` instead of bitflags' debug format `TypeName(A | B)`.
- `data_runs()` gives the absolute LCN of a run that follows a sparse run. With mft 0.7.0 it was
  relative to the sparse run's (zero) offset.
- `PyMftAttributeX30.logical_size` and `physical_size` are no longer swapped.
- `$STANDARD_INFORMATION` attributes from NTFS 1.2 (48 bytes) report 0 for `owner_id`,
  `security_id`, `quota` and `usn` instead of reading past the attribute.
- Named resident attributes (such as `$BITMAP:$SDH`) return their own value as `data`. With
  mft 0.7.0 it was read from the wrong offset.

## [0.7.0]

- Align package version with `mft` core version (`0.7.0`).
- Migrate to newer PyO3 APIs (Bound / IntoPyObject) and restore compilation on modern toolchains.
- Modernize packaging (maturin `>=1.0`) and add GitHub Actions CI/release workflows (including Linux aarch64 wheels via zig cross-compilation).

## [0.6.1]

- Massive dependency update
