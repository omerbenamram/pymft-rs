import collections.abc
import csv
import datetime
import importlib.metadata
import io
import itertools
import json
import os
import sys
import threading
import warnings

import pytest

from pathlib import Path

import mft
from mft import PyMftParser, PyMftEntry

ENTRY_SIZE = 1024


@pytest.fixture
def sample_mft() -> Path:
    p = Path(__file__).parent.parent / "samples" / "MFT"
    assert p.exists()

    return p


def test_it_works(sample_mft: Path):
    with open(sample_mft, "rb") as m:
        parser = PyMftParser(m)

        sample_record: PyMftEntry = next(parser.entries())

        assert sample_record.entry_id == 0
        assert sample_record.full_path == "$MFT"


def test_iter_attributes(sample_mft: Path):
    with open(sample_mft, "rb") as m:
        parser = PyMftParser(m)

        sample_record: PyMftEntry = next(parser.entries())

        l = list(sample_record.attributes())
        assert len(l) == 4


def test_datetimes_are_converted_properly(sample_mft: Path):
    with open(sample_mft, "rb") as m:
        parser = PyMftParser(m)

        sample_record: PyMftEntry = next(parser.entries())

        attribute = next(sample_record.attributes())

        content = attribute.attribute_content

        assert content.created.tzinfo == datetime.timezone.utc


def test_doesnt_yield_zeroed_entries(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))

    # Reading a zeroed record's attributes would raise.
    for entry in parser.entries():
        for _attribute in entry.attributes():
            pass




def test_datetime_values(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))
    sample_record: PyMftEntry = next(parser.entries())
    content = next(sample_record.attributes()).attribute_content

    expected = datetime.datetime(2007, 6, 30, 12, 50, 52, 252395, tzinfo=datetime.timezone.utc)
    assert content.created == expected
    assert content.modified == expected
    assert content.mft_modified == expected
    assert content.accessed == expected


def test_entry_header_fields(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))

    entry: PyMftEntry = next(parser.entries())

    assert entry.hard_link_count == 1
    assert entry.flags == "ALLOCATED"

    attribute = next(entry.attributes())
    assert attribute.attribute_content.file_flags == "FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM"
    assert attribute.data_flags == "(empty)"


def entry_by_id(sample_mft: Path, entry_id: int) -> PyMftEntry:
    for entry in PyMftParser(str(sample_mft)).entries():
        if entry.entry_id == entry_id:
            return entry
    raise AssertionError(f"entry {entry_id} not found")


def attribute(entry: PyMftEntry, type_code: int):
    return next(a for a in entry.attributes() if a.type_code == type_code)


def attribute_content(entry: PyMftEntry, type_code: int):
    return attribute(entry, type_code).attribute_content


def test_full_path_uses_backslashes(sample_mft: Path):
    assert entry_by_id(sample_mft, 29).full_path == "WINDOWS\\system32"


def test_non_resident_data_runs(sample_mft: Path):
    content = attribute_content(entry_by_id(sample_mft, 0), 0x80)

    runs = [(r.lcn_offset, r.lcn_length, r.is_sparse) for r in content.data_runs()]
    assert runs == [
        (205374, 4536, False),
        (261023, 1288, False),
        (230736, 336, False),
        (399772, 384, False),
    ]


def test_sparse_data_run(sample_mft: Path):
    # $BadClus:$Bad covers the whole volume with one sparse run.
    entry = entry_by_id(sample_mft, 8)
    bad = next(a for a in entry.attributes() if a.type_code == 0x80 and a.name == "$Bad")

    runs = [(r.lcn_offset, r.lcn_length, r.is_sparse) for r in bad.attribute_content.data_runs()]
    assert runs == [(0, 616124, True)]


@pytest.fixture(params=[(0, -1), (1, -0x80_0000)], ids=["the first run", "a later run"])
def mft_with_a_run_before_the_volume(request, sample_mft: Path) -> Path:
    """`samples/MFT` with a run of `$MFT`'s `$DATA` that starts before the first cluster. The
    offset of a run is signed, and counts from the start of the run before it."""
    run, offset = request.param
    data = bytearray(sample_mft.read_bytes())
    attribute = attribute_offset(data, 0, 0x80)
    runs = attribute + int.from_bytes(data[attribute + 0x20 : attribute + 0x22], "little")
    # Each of its runs is the byte 0x32, a length of 2 bytes and an offset of 3 bytes.
    assert data[runs + run * 6] == 0x32
    data[runs + run * 6 + 3 : runs + run * 6 + 6] = offset.to_bytes(3, "little", signed=True)
    path = request.getfixturevalue("tmp_path") / "MFT"
    path.write_bytes(data)
    return path


def test_a_data_run_before_the_first_cluster_is_an_error(mft_with_a_run_before_the_volume: Path):
    # mft 0.11.0 returned cluster 16,777,215 for the first run, and one near 2^64 for the later.
    data = attribute(PyMftParser(str(mft_with_a_run_before_the_volume)).get_entry(0), 0x80)

    with pytest.raises(RuntimeError, match="Failed to decode data runs"):
        data.attribute_content


def test_a_data_run_before_the_first_cluster_is_in_the_errors_of_the_json(
    mft_with_a_run_before_the_volume: Path,
):
    entry = json.loads(next(PyMftParser(str(mft_with_a_run_before_the_volume)).entries_json()))

    assert entry["errors"] == ["Failed to decode data runs"]
    assert [a["header"]["type_code"] for a in entry["attributes"]] == [
        "StandardInformation",
        "FileName",
        "BITMAP",
    ]


def test_index_root_entries(sample_mft: Path):
    content = attribute_content(entry_by_id(sample_mft, 29), 0x90)

    assert content.is_large_index
    assert content.index_node_length == 392

    entries = content.index_entries()
    assert len(entries) == 3
    first = entries[0]
    assert first.mft_reference_entry_id == 595
    assert first.mft_reference_entry_sequence == 1
    assert first.flags == "INDEX_ENTRY_NODE"
    assert first.fname_info.name == "eventtriggers.exe"
    assert first.fname_info.parent_entry_id == 29


def test_volume_attributes(sample_mft: Path):
    entry = PyMftParser(str(sample_mft)).get_entry(3)

    assert attribute_content(entry, 0x60).name == ""
    info = attribute_content(entry, 0x70)
    assert (info.major_version, info.minor_version) == (3, 1)
    assert info.flags == "(empty)"
    assert info.flags_value == 0
    # 8 reserved bytes, then NTFS 3.1 and no volume flags.
    assert attribute(entry, 0x70).raw_value == b"\x00" * 8 + b"\x03\x01\x00\x00"
    # Non-resident $DATA has no resident value.
    assert attribute(PyMftParser(str(sample_mft)).get_entry(0), 0x80).raw_value is None


def test_reparse_points():
    # Four records from the Narcos Windows 10 $MFT (Digital Corpora, CC0): entries 27557,
    # 28654, 84786 and 22487.
    path = Path(__file__).parent.parent / "samples" / "reparse_points"
    junction, symlink, app_exec_link, wci = (
        attribute_content(entry, 0xC0) for entry in PyMftParser(str(path)).entries()
    )

    # `Users\Default User`
    assert (junction.tag, junction.tag_name, junction.reparse_type) == (
        0xA0000003,
        "MOUNT_POINT",
        "MountPoint",
    )
    assert junction.substitute_name == "\\??\\C:\\Users\\Default"
    assert junction.print_name == "C:\\Users\\Default"
    assert junction.is_relative is None
    assert junction.data is None

    # `Users\All Users`
    assert symlink.reparse_type == "SymbolicLink"
    assert symlink.print_name == "C:\\ProgramData"
    assert symlink.is_relative is False

    # `WindowsApps\MicrosoftEdge.exe`
    assert app_exec_link.reparse_type == "AppExecLink"
    assert app_exec_link.package_id == "Microsoft.MicrosoftEdge_8wekyb3d8bbwe"
    assert app_exec_link.app_user_model_id == "Microsoft.MicrosoftEdge_8wekyb3d8bbwe!MicrosoftEdge"
    assert app_exec_link.target_path == "C:\\Windows\\System32\\SystemUWPLauncher.exe"
    assert app_exec_link.substitute_name is None

    # A Windows Container Isolation placeholder: a documented tag with no decoder.
    assert (wci.tag_name, wci.reparse_type, wci.guid) == ("WCI", "Other", None)
    assert wci.data == bytes.fromhex("01000000000000007a04b779e4f5ef428db10e504254f2c90000")


def test_security_descriptor(sample_mft: Path):
    # $Volume keeps its descriptor in the record.
    descriptor = attribute_content(PyMftParser(str(sample_mft)).get_entry(3), 0x50)
    assert descriptor.revision == 1
    assert descriptor.control == "SE_DACL_PRESENT | SE_SELF_RELATIVE"
    assert descriptor.control_value == 0x8004
    assert (descriptor.owner, descriptor.group) == ("S-1-5-32-544", "S-1-5-32-544")
    assert descriptor.sacl is None
    assert descriptor.dacl.revision == 2
    system, admins = descriptor.dacl.entries()
    assert (system.ace_type, system.ace_type_name, system.sid) == (0, "ACCESS_ALLOWED", "S-1-5-18")
    assert (system.flags, system.flags_value) == ("(empty)", 0)
    assert system.access_mask == 0x12019F
    assert system.object_type is None
    assert system.data == b""
    assert admins.sid == "S-1-5-32-544"


def test_view_index_entries(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))

    # $Secure: one entry in the root of each of its indexes.
    sdh, sii = (
        a.attribute_content.view_entries()
        for a in parser.get_entry(9).attributes()
        if a.type_code == 0x90
    )
    assert [(e.value_type, e.hash, e.security_id, e.sds_offset, e.sds_length) for e in sdh] == [
        ("SecurityDescriptor", 0x8048FB19, 301, 9648, 236)
    ]
    assert (sdh[0].flags, sdh[0].flags_value) == ("INDEX_ENTRY_NODE", 1)
    assert [(e.hash, e.security_id) for e in sii] == [(0x63D46E04, 305)]
    assert sdh[0].owner_id is None and sdh[0].change_time is None and sdh[0].key is None

    # $Extend\$Quota: the owner id of the Administrators SID, and the quota entries.
    owners, quotas = (
        a.attribute_content.view_entries()
        for a in parser.get_entry(24).attributes()
        if a.type_code == 0x90
    )
    assert [(e.value_type, e.sid, e.owner_id) for e in owners] == [
        ("QuotaOwner", "S-1-5-32-544", 256)
    ]
    default, admins = quotas
    assert (default.value_type, default.owner_id, default.sid) == ("Quota", 1, None)
    assert (admins.owner_id, admins.sid) == (256, "S-1-5-32-544")
    assert (admins.version, admins.quota_flags, admins.bytes_used) == (2, 1, 0)
    assert (admins.warning_limit, admins.hard_limit) == (-1, -1)
    assert admins.change_time == datetime.datetime(
        2007, 6, 30, 12, 50, 53, 233806, tzinfo=datetime.timezone.utc
    )
    assert admins.exceeded_time is None

    # $Extend\$ObjId
    (object_id,) = attribute_content(parser.get_entry(25), 0x90).view_entries()
    assert object_id.value_type == "ObjectId"
    assert object_id.object_id == "9FE44B58-2709-11DC-A06B-DB3099BEAE3C"
    assert (object_id.mft_reference_entry_id, object_id.mft_reference_entry_sequence) == (5321, 2)
    assert object_id.birth_volume_id == "00000000-0000-0000-0000-000000000000"

    # A directory's $I30 index has no view entries.
    system32 = attribute_content(parser.get_entry(29), 0x90)
    assert system32.view_entries() == []
    assert system32.index_entries()


def test_extended_attributes():
    # Record 87354 (`Windows/System32/vm3dum64.dll`) of the Narcos Windows 10 $MFT (Digital
    # Corpora, CC0).
    path = Path(__file__).parent.parent / "samples" / "entry_87354_extended_attributes"
    entry = next(PyMftParser(str(path)).entries())

    info = attribute_content(entry, 0xD0)
    assert (info.packed_ea_size, info.need_ea_count, info.unpacked_ea_size) == (168, 0, 180)

    catalog_hint, cache = attribute_content(entry, 0xE0).entries()
    assert (catalog_hint.name, catalog_hint.value_type) == ("$CI.CATALOGHINT", "CatalogHint")
    assert catalog_hint.catalog == "oem10.cat"
    assert (catalog_hint.flags, catalog_hint.flags_value) == ("(empty)", 0)
    assert catalog_hint.data is None
    assert (cache.name, cache.value_type, cache.catalog) == ("$KERNEL.PURGE.ESBCACHE", "Other", None)
    assert len(cache.data) == 0x6C
    assert cache.data[:4] == b"\x6c\x00\x00\x00"


def test_entry_header_extras(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))

    mft = parser.get_entry(0)
    assert (mft.flags_value, mft.is_allocated, mft.is_dir) == (1, True, False)
    assert mft.lsn == 77648146
    assert mft.valid_fixup is True

    root = parser.get_entry(5)
    assert (root.flags_value, root.is_dir) == (3, True)


def test_flag_values(sample_mft: Path):
    entry = PyMftParser(str(sample_mft)).get_entry(0)
    attribute = next(entry.attributes())
    assert attribute.data_flags_value == 0
    # FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM
    assert attribute.attribute_content.file_flags_value == 0x6
    assert attribute_content(entry, 0x30).flags_value == 0x6


def test_non_resident_sizes(sample_mft: Path):
    data = attribute_content(PyMftParser(str(sample_mft)).get_entry(0), 0x80)

    assert (data.vcn_first, data.vcn_last) == (0, 6543)
    assert data.allocated_length == data.file_size == data.valid_data_length == 13402112
    assert data.unit_compression_size == 0
    assert data.total_allocated is None


def test_named_resident_attribute_data(sample_mft: Path):
    entry = entry_by_id(sample_mft, 9)
    sdh = next(a for a in entry.attributes() if a.type_code == 0xB0 and a.name == "$SDH")

    assert sdh.attribute_content.data == b"\x03" + b"\x00" * 7


def test_attribute_list_entries(sample_mft: Path):
    content = attribute_content(entry_by_id(sample_mft, 3498), 0x20)

    entries = [(e.attribute_type, e.lowest_vcn, e.name) for e in content.entries()]
    assert entries == [(0x10, 0, ""), (0x30, 0, ""), (0x80, 0, "")]
    # $DATA lives in extension record 4711.
    segments = [(e.segment_entry_id, e.segment_entry_sequence) for e in content.entries()]
    assert segments == [(3498, 1), (3498, 1), (4711, 2)]
    # The entries can be iterated again.
    assert len(list(content.entries())) == 3


def test_parser_can_be_iterated_more_than_once(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))

    first = [entry.entry_id for entry in parser.entries()]
    second = [entry.entry_id for entry in parser.entries()]

    assert first == second
    assert len(next(iter(parser.entries_json()))) > 0
    assert parser.number_of_entries() == 13088


def test_get_entry(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))

    root = parser.get_entry(5)
    assert root.entry_id == 5
    assert root.full_path == "."
    assert root.flags == "ALLOCATED | INDEX_PRESENT"

    iterated = entry_by_id(sample_mft, 46)
    looked_up = parser.get_entry(46)
    assert looked_up.full_path == iterated.full_path
    assert looked_up.file_size == iterated.file_size
    assert len(list(looked_up.attributes())) == len(list(iterated.attributes()))


def test_get_entry_while_iterating(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))
    entries = parser.entries()

    assert next(entries).entry_id == 0
    assert parser.get_entry(5).full_path == "."
    # The iterator carries on from where it was.
    assert next(entries).entry_id == 1


def test_get_entry_of_a_zeroed_record(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))

    # Entry 16's record is all zeroes, so `entries()` skips it.
    assert 16 not in [entry.entry_id for entry in itertools.islice(parser.entries(), 20)]
    assert parser.get_entry(16) is None


def test_get_entry_past_the_end(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))

    with pytest.raises(IndexError):
        parser.get_entry(parser.number_of_entries())
    with pytest.raises(IndexError):
        parser.get_entry(-1)


@pytest.fixture
def mft_with_a_bad_entry(sample_mft: Path, tmp_path: Path) -> Path:
    """`samples/MFT` with entry 3's signature broken."""
    data = bytearray(sample_mft.read_bytes())
    data[3 * ENTRY_SIZE : 3 * ENTRY_SIZE + 4] = b"XXXX"
    path = tmp_path / "MFT"
    path.write_bytes(data)
    return path


@pytest.fixture
def mft_with_a_bad_attribute(sample_mft: Path, tmp_path: Path) -> Path:
    """`samples/MFT` with an unknown type code in entry 0's first attribute."""
    data = bytearray(sample_mft.read_bytes())
    first_attribute = int.from_bytes(data[0x14:0x16], "little")
    data[first_attribute : first_attribute + 4] = (0x11).to_bytes(4, "little")
    path = tmp_path / "MFT"
    path.write_bytes(data)
    return path


def test_a_timestamp_past_the_year_9999_is_the_latest_datetime(sample_mft: Path):
    """Windows takes file times up to the year 30828, which `datetime` can't hold."""
    data = bytearray(sample_mft.read_bytes())
    created = resident_content_offset(data, 0, 0x10)
    data[created : created + 8] = (0x7000000000000000).to_bytes(8, "little")

    with pytest.warns(UserWarning, match="past the supported range"):
        entry = PyMftParser(io.BytesIO(data)).get_entry(0)
        created = attribute_content(entry, 0x10).created

    assert created == datetime.datetime(
        9999, 12, 30, 22, 0, 0, 999999, tzinfo=datetime.timezone.utc
    )
    assert entry.full_path == "$MFT"


def test_a_bad_entry_raises_and_iteration_goes_on(mft_with_a_bad_entry: Path):
    entries = PyMftParser(str(mft_with_a_bad_entry)).entries()

    assert [next(entries).entry_id for _ in range(3)] == [0, 1, 2]
    with pytest.raises(RuntimeError, match="signature"):
        next(entries)
    assert next(entries).entry_id == 4


def test_an_mft_whose_start_is_wiped_is_read(sample_mft: Path):
    # The record size comes from the first intact record of the first 4 MiB. mft 0.11.0 looked
    # at the first 64 KiB, and raised `RuntimeError` for this file.
    data = bytearray(sample_mft.read_bytes())
    wiped = 1024 * ENTRY_SIZE
    data[:wiped] = bytes(wiped)

    entries = list(PyMftParser(io.BytesIO(bytes(data))).entries())

    assert entries[0].entry_id == 1024
    # Its directories were in the wiped part.
    assert entries[0].full_path == "[Orphaned]\\monitor2.inf"
    assert len(entries) == 12_052


def test_an_mft_without_a_record_in_its_first_4_mib_is_an_error(sample_mft: Path):
    data = bytearray(sample_mft.read_bytes())
    wiped = 4096 * ENTRY_SIZE
    data[:wiped] = bytes(wiped)

    with pytest.raises(RuntimeError, match="could not determine MFT entry size"):
        PyMftParser(io.BytesIO(bytes(data)))


@pytest.mark.parametrize("method", ["entries", "entries_json", "entries_csv"])
def test_skip_errors_skips_a_bad_entry(mft_with_a_bad_entry: Path, method: str):
    parser = PyMftParser(str(mft_with_a_bad_entry), skip_errors=True)

    with pytest.warns(RuntimeWarning, match="^Skipping entry 3: RuntimeError: ") as record:
        records = list(getattr(parser, method)())

    assert len(record) == 1
    # One fewer than the 13,068 entries of `samples/MFT` that aren't zeroed.
    assert len(records) == 13_067


@pytest.mark.filterwarnings("error::RuntimeWarning")
def test_skip_errors_warnings_can_be_errors(mft_with_a_bad_entry: Path):
    parser = PyMftParser(str(mft_with_a_bad_entry), skip_errors=True)

    with pytest.raises(RuntimeWarning, match="entry 3") as raised:
        list(parser.entries())

    assert isinstance(raised.value.__cause__, RuntimeError)


def test_a_bad_attribute_raises_and_iteration_goes_on(mft_with_a_bad_attribute: Path):
    attributes = PyMftParser(str(mft_with_a_bad_attribute)).get_entry(0).attributes()

    with pytest.raises(RuntimeError, match="Unknown `AttributeType`"):
        next(attributes)
    assert [a.type_name for a in attributes] == ["FileName", "DATA", "BITMAP"]


def test_skip_errors_skips_a_bad_attribute(mft_with_a_bad_attribute: Path):
    entry = next(PyMftParser(str(mft_with_a_bad_attribute), skip_errors=True).entries())

    with pytest.warns(RuntimeWarning, match="^Skipping attribute 0 of entry 0: "):
        assert [a.type_name for a in entry.attributes()] == ["FileName", "DATA", "BITMAP"]


def test_skip_errors_still_raises_read_errors(sample_mft: Path):
    class FailingFile(io.BytesIO):
        """Fails to read past the first 32 entries."""

        def read(self, size: int | None = -1) -> bytes:
            if self.tell() >= 32 * ENTRY_SIZE:
                raise OSError("bad sector")
            return super().read(size)

    parser = PyMftParser(FailingFile(sample_mft.read_bytes()), skip_errors=True)

    with pytest.raises(OSError, match="bad sector"):
        list(parser.entries())


def test_entries_bodyfile(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))
    chunks = list(parser.entries_bodyfile())

    # Split on "\n" only: names can hold U+2028 and other characters `splitlines` breaks on.
    lines = "".join(chunks).split("\n")[:-1]
    assert len(lines) == 26132
    # MD5|name|inode|mode|UID|GID|size|atime|mtime|ctime|crtime
    assert lines[0].split("|")[:3] == ["0", "/$MFT ($FILE_NAME)", "0-48-3"]
    assert lines[1].split("|")[:3] == ["0", "/$MFT", "0-128-1"]
    assert all(len(line.split("|")) == 11 for line in lines)
    # One chunk per file, each ending its last line.
    assert all(chunk.endswith("\n") for chunk in chunks)


def test_data_streams(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))

    # The unnamed stream is in an extension record, the Zone.Identifier ADS in the base one.
    streams = parser.data_streams(12938)
    assert [(s.name, s.record_entry_id, s.is_resident) for s in streams] == [
        ("", 12940, False),
        ("Zone.Identifier", 12938, True),
    ]
    assert streams[0].data is None
    assert streams[1].data == b"[ZoneTransfer]\r\nZoneId=3\r\n"
    assert streams[1].size == len(streams[1].data)
    assert repr(streams[1]) == (
        "<PyMftDataStream name='Zone.Identifier' size=26 record_entry_id=12938 is_resident=True>"
    )

    # An all-zero record.
    assert parser.get_entry(16) is None
    assert parser.data_streams(16) == []

    # The extension record's stream belongs to file 12938, listed above.
    assert parser.data_streams(12940) == []

    with pytest.raises(IndexError):
        parser.data_streams(parser.number_of_entries())


def test_data_streams_of_an_extension_record_its_base_does_not_list(sample_mft: Path):
    # Entry 12940 is an extension record of 12938. With its base reference's sequence number
    # bumped, it no longer belongs to the file now in record 12938, so its stream is its own.
    data = bytearray(sample_mft.read_bytes())
    sequence = 12940 * ENTRY_SIZE + 0x20 + 6
    data[sequence] ^= 0xFF
    parser = PyMftParser(io.BytesIO(bytes(data)))

    assert [(s.name, s.record_entry_id) for s in parser.data_streams(12940)] == [("", 12940)]
    assert [(s.name, s.record_entry_id) for s in parser.data_streams(12938)] == [
        ("Zone.Identifier", 12938)
    ]


@pytest.fixture
def mft_with_a_malformed_attribute_after_a_stream(sample_mft: Path) -> io.BytesIO:
    """Entry 12938's `$END` marker, after its `Zone.Identifier` stream, is replaced by an
    attribute with a length of 0, which ends the walk over its attributes."""
    data = bytearray(sample_mft.read_bytes())
    end = attribute_offset(data, 12938, 0xFFFF_FFFF)
    data[end : end + 8] = (0x100).to_bytes(4, "little") + bytes(4)
    return io.BytesIO(bytes(data))


def test_data_streams_keeps_the_streams_before_a_malformed_attribute(
    mft_with_a_malformed_attribute_after_a_stream: io.BytesIO,
):
    parser = PyMftParser(mft_with_a_malformed_attribute_after_a_stream, skip_errors=True)

    with pytest.warns(
        RuntimeWarning, match="^Skipping the rest of the attributes of entry 12938: OSError"
    ) as caught:
        streams = parser.data_streams(12938)

    assert len(caught) == 1
    assert [(s.name, s.record_entry_id) for s in streams] == [
        ("", 12940),
        ("Zone.Identifier", 12938),
    ]


def test_data_streams_raises_for_a_malformed_attribute(
    mft_with_a_malformed_attribute_after_a_stream: io.BytesIO,
):
    parser = PyMftParser(mft_with_a_malformed_attribute_after_a_stream)

    with pytest.raises(OSError) as raised:
        parser.data_streams(12938)
    assert "$DATA" not in str(raised.value)


@pytest.mark.filterwarnings("error::UserWarning")
def test_bodyfile_warnings_of_a_skipped_record_are_its_own(sample_mft: Path):
    # Entry 12941 is an extension record, which has no bodyfile lines of its own, and 12942 the
    # next file. A warning about 12941 (its fixup) mustn't cost 12942 its lines.
    data = bytearray(sample_mft.read_bytes())
    expected = list(PyMftParser(io.BytesIO(bytes(data))).entries_bodyfile())
    data[12941 * ENTRY_SIZE + 510] ^= 0xFF
    lines = PyMftParser(io.BytesIO(bytes(data))).entries_bodyfile()

    seen, warned = [], 0
    while True:
        try:
            seen.append(next(lines))
        except UserWarning:
            warned += 1
        except StopIteration:
            break

    # The warning is raised for 12941 alone, and 12942 is returned.
    assert warned == 1
    assert seen == expected
    assert any("|12942-" in chunk for chunk in seen)


def entry_summaries(entries):
    return [(entry.entry_id, entry.sequence, entry.full_path) for entry in entries]


def test_moving_the_file_object_does_not_move_the_parser(sample_mft: Path):
    expected = entry_summaries(itertools.islice(PyMftParser(str(sample_mft)).entries(), 6))

    with open(sample_mft, "rb") as m:
        entries = PyMftParser(m).entries()
        seen = []
        for position in (0, 5 * ENTRY_SIZE, 123, 0, 2 * ENTRY_SIZE, 0):
            seen.append(next(entries))
            m.seek(position)
            m.read(10)

    assert entry_summaries(seen) == expected


def test_two_parsers_can_share_a_file_object(sample_mft: Path):
    expected = entry_summaries(itertools.islice(PyMftParser(str(sample_mft)).entries(), 50))

    with open(sample_mft, "rb") as m:
        first, second = PyMftParser(m), PyMftParser(m)
        pairs = list(itertools.islice(zip(first.entries(), second.entries()), 50))
        # Entry 30's record is far from where the iterators are.
        assert first.get_entry(30).entry_id == second.get_entry(30).entry_id == 30

    assert entry_summaries(a for a, _ in pairs) == expected
    assert entry_summaries(b for _, b in pairs) == expected


def test_moving_the_file_object_does_not_move_the_parser_between_fetches(sample_mft: Path):
    # The file object is read 64 KiB at a time. 200 entries take four fetches, each with the
    # object's position somewhere else.
    expected = entry_summaries(itertools.islice(PyMftParser(str(sample_mft)).entries(), 200))

    with open(sample_mft, "rb") as m:
        entries = PyMftParser(m).entries()
        seen = []
        for number in range(200):
            seen.append(next(entries))
            m.seek((number * 7919) % (300 * ENTRY_SIZE))
            m.read(10)
        # Back in an earlier window, and on in a later one.
        parser = PyMftParser(m)
        m.seek(123)
        assert [parser.get_entry(n).entry_id for n in (190, 3, 70, 500, 4)] == [190, 3, 70, 500, 4]

    assert entry_summaries(seen) == expected


def test_file_size_reads_extension_records(sample_mft: Path):
    # The $DATA of entry 3498 is in an extension record, named by its $ATTRIBUTE_LIST.
    entry = entry_by_id(sample_mft, 3498)
    assert entry.full_path == "WINDOWS\\system32\\config\\system.LOG"
    assert 0x80 not in [a.type_code for a in entry.attributes()]
    assert entry.file_size == 1024


def test_file_size_is_of_the_unnamed_stream(sample_mft: Path):
    # The base record of entry 12938 only holds a named stream (26 bytes). The unnamed one, which
    # is empty, is in an extension record.
    entry = entry_by_id(sample_mft, 12938)
    streams = [a.name for a in entry.attributes() if a.type_code == 0x80]
    assert streams == ["Zone.Identifier"]
    assert entry.file_size == 0


def test_file_size_matches_csv(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))
    rows = csv.DictReader(io.StringIO(b"".join(parser.entries_csv()).decode()))
    sizes = {int(row["EntryId"]): int(row["FileSize"]) for row in rows}
    assert sizes == {entry.entry_id: entry.file_size for entry in parser.entries()}


def attribute_offset(data: bytes, entry_id: int, type_code: int) -> int:
    """Where the first attribute of this type starts in an entry's record."""
    record = entry_id * ENTRY_SIZE
    offset = record + int.from_bytes(data[record + 0x14 : record + 0x16], "little")
    while int.from_bytes(data[offset : offset + 4], "little") != type_code:
        offset += int.from_bytes(data[offset + 4 : offset + 8], "little")
    return offset


def resident_content_offset(data: bytes, entry_id: int, type_code: int) -> int:
    """Where the content of the first attribute of this type starts, when it is resident."""
    attribute = attribute_offset(data, entry_id, type_code)
    return attribute + int.from_bytes(data[attribute + 0x14 : attribute + 0x16], "little")


class CountingReads(io.BytesIO):
    reads = 0

    def read(self, size=-1):
        self.reads += 1
        return super().read(size)


def test_file_size_reads_no_more_than_it_needs(sample_mft: Path):
    source = CountingReads(sample_mft.read_bytes())
    parser = PyMftParser(source)

    def reads_of(entry_id: int) -> int:
        # Once before, to have the directories of its path cached.
        parser.get_entry(entry_id)
        before = source.reads
        parser.get_entry(entry_id)
        return source.reads - before

    # No $ATTRIBUTE_LIST: the record itself.
    assert parser.get_entry(209).file_size == 231
    assert reads_of(209) == 1

    # An $ATTRIBUTE_LIST that names a $DATA in another record: that record too.
    assert parser.get_entry(3498).file_size == 1024
    assert reads_of(3498) == 2


def test_file_size_with_a_list_that_does_not_name_the_records(sample_mft: Path):
    # An $ATTRIBUTE_LIST that fails to parse doesn't say where the file's other records are
    # (nor does a non-resident one, which is outside the MFT). The parser finds them by reading
    # every record, once.
    data = bytearray(sample_mft.read_bytes())
    for entry_id in (3498, 3499):
        value = resident_content_offset(data, entry_id, 0x20)
        data[value + 4 : value + 6] = b"\0\0"  # The first entry's length.

    source = CountingReads(bytes(data))
    parser = PyMftParser(source)
    # The whole MFT, 64 KiB at a time.
    before = source.reads
    assert parser.get_entry(3498).file_size == 1024
    assert source.reads - before >= len(data) // (64 * ENTRY_SIZE)

    # Not again: the entry's record, its parent directories' and its extension record.
    before = source.reads
    assert parser.get_entry(3499).file_size == 1024
    assert parser.get_entry(3498).file_size == 1024
    assert source.reads - before <= 10

    rows = csv.DictReader(io.StringIO(b"".join(parser.entries_csv()).decode()))
    sizes = {int(row["EntryId"]): int(row["FileSize"]) for row in rows}
    assert sizes[3498] == sizes[3499] == 1024


def test_file_size_leaves_out_data_that_fails_to_parse(sample_mft: Path):
    # Entry 209 has one $DATA, resident. Its value now ends past the record, so the CSV has no
    # $DATA to take a size from.
    data = bytearray(sample_mft.read_bytes()[: 256 * ENTRY_SIZE])
    offset = attribute_offset(data, 209, 0x80)
    data[offset + 0x10 : offset + 0x14] = (5000).to_bytes(4, "little")

    parser = PyMftParser(io.BytesIO(bytes(data)))
    rows = csv.DictReader(io.StringIO(b"".join(parser.entries_csv()).decode()))
    assert {int(row["EntryId"]): row["FileSize"] for row in rows}[209] == "0"
    assert parser.get_entry(209).file_size == 0


class CallsBack(io.BytesIO):
    """A file object whose next `read` calls `callback` first, keeping what that raises."""

    callback = None
    raised = None

    def read(self, size=-1):
        callback, self.callback = self.callback, None
        if callback is not None:
            try:
                callback()
            except Exception as error:
                self.raised = error
        return super().read(size)


def run_or_fail(function):
    """Runs on a thread, so that a call that waits for itself fails the test instead."""
    thread = threading.Thread(target=function, daemon=True)
    thread.start()
    thread.join(timeout=30)
    assert not thread.is_alive(), "still waiting"


@pytest.mark.parametrize("method", ["entries", "entries_json", "entries_csv"])
def test_an_iterator_called_from_its_own_read_raises(sample_mft: Path, method: str):
    # More than is fetched at a time (64 KiB), so iterating goes back to `read`.
    source = CallsBack(sample_mft.read_bytes()[: 256 * ENTRY_SIZE])
    entries = getattr(PyMftParser(source), method)()
    total = len(list(getattr(PyMftParser(source), method)()))
    next(entries)

    source.callback = lambda: next(entries)
    seen = []
    run_or_fail(lambda: seen.extend(entries))

    assert isinstance(source.raised, RuntimeError)
    assert "the parser is already in use by this thread" in str(source.raised)
    # The call that was running went on.
    assert len(seen) == total - 1


def test_a_parser_called_from_its_own_read_raises(sample_mft: Path):
    source = CallsBack(sample_mft.read_bytes()[: 256 * ENTRY_SIZE])
    parser = PyMftParser(source)

    source.callback = lambda: parser.get_entry(0)
    entries = []
    # Past what was fetched with the first entries.
    run_or_fail(lambda: entries.append(parser.get_entry(200)))

    assert isinstance(source.raised, RuntimeError)
    assert "the parser is already in use by this thread" in str(source.raised)
    assert entries[0].entry_id == 200


@pytest.mark.parametrize("as_path", [str, Path, os.fsencode], ids=["str", "Path", "bytes"])
def test_path_types(sample_mft: Path, as_path):
    assert PyMftParser(as_path(sample_mft)).get_entry(0).full_path == "$MFT"


def test_path_like_object(sample_mft: Path):
    class Located:
        def __fspath__(self):
            return os.fsencode(sample_mft)

    assert PyMftParser(Located()).get_entry(0).full_path == "$MFT"


@pytest.mark.skipif(sys.platform != "linux", reason="needs file names that are any bytes")
def test_path_that_is_not_utf8(sample_mft: Path, tmp_path: Path):
    path = os.fsencode(tmp_path) + b"/mft_\xff.bin"
    with open(path, "wb") as copy:
        copy.write(sample_mft.read_bytes()[: 16 * ENTRY_SIZE])

    # As `os.listdir()` and `sys.argv` give it, and as bytes.
    for name in (os.fsdecode(path), Path(os.fsdecode(path)), path):
        assert PyMftParser(name).number_of_entries() == 16


def test_missing_file_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        PyMftParser(tmp_path / "missing")


def test_text_file_is_a_type_error(sample_mft: Path):
    with open(sample_mft, encoding="latin-1") as text:
        with pytest.raises(TypeError, match="binary mode"):
            PyMftParser(text)
    with pytest.raises(TypeError, match="binary mode"):
        PyMftParser(io.StringIO("FILE"))


@pytest.mark.parametrize("value", [5, None, 1.5, object(), bytearray(b"MFT")])
def test_other_types_are_a_type_error(value):
    with pytest.raises(TypeError, match="expected a path .* not " + type(value).__name__):
        PyMftParser(value)


def test_a_file_object_with_a_path_is_read_as_a_file_object(sample_mft: Path, tmp_path: Path):
    # Like fsspec's `LocalFileOpener`, or a wrapper that decompresses: the object's `read` gives
    # the content, which isn't what is on disk under its name.
    class Opened(io.BytesIO):
        def __fspath__(self):
            return str(tmp_path / "compressed.gz")

    (tmp_path / "compressed.gz").write_bytes(b"not an MFT")
    parser = PyMftParser(Opened(sample_mft.read_bytes()[: 16 * ENTRY_SIZE]))
    assert parser.number_of_entries() == 16
    assert parser.get_entry(0).full_path == "$MFT"


def test_a_path_like_with_only_read_is_a_path(sample_mft: Path):
    class Located:
        def __fspath__(self):
            return str(sample_mft)

        def read(self):
            raise AssertionError("not a file object: it has no seek")

    assert PyMftParser(Located()).get_entry(0).full_path == "$MFT"


@pytest.fixture
def mft_with_a_bad_fixup(sample_mft: Path) -> io.BytesIO:
    """The first sector of entry 3 doesn't end with the update sequence number, which the mft
    crate logs a warning about."""
    data = bytearray(sample_mft.read_bytes()[: 16 * ENTRY_SIZE])
    data[3 * ENTRY_SIZE + 510] ^= 0xFF
    return io.BytesIO(bytes(data))


def test_a_logged_warning_is_a_python_warning(mft_with_a_bad_fixup: io.BytesIO):
    parser = PyMftParser(mft_with_a_bad_fixup)
    with pytest.warns(UserWarning, match="fixup bytes are not equal") as caught:
        entry = parser.get_entry(3)
    assert entry.valid_fixup is False
    assert len(caught) == 1
    # Reported at the caller's line, as `warnings.warn` does.
    assert caught[0].filename == __file__


@pytest.mark.filterwarnings("error::UserWarning")
def test_logged_warnings_can_be_errors(mft_with_a_bad_fixup: io.BytesIO):
    parser = PyMftParser(mft_with_a_bad_fixup)
    with pytest.raises(UserWarning, match="fixup bytes are not equal"):
        parser.get_entry(3)

    for method in ("entries", "entries_json", "entries_csv"):
        entries = getattr(parser, method)()
        for _ in range(3):
            next(entries)
        with pytest.raises(UserWarning, match="fixup bytes are not equal"):
            next(entries)
        # The iterator has stepped past entry 3.
        assert len(list(entries)) == 12


@pytest.mark.filterwarnings("always::UserWarning")
def test_a_warnings_hook_can_use_the_parser(mft_with_a_bad_fixup: io.BytesIO, monkeypatch):
    parser = PyMftParser(mft_with_a_bad_fixup)
    entries = parser.entries()
    seen = []

    def hook(message, *args, **kwargs):
        seen.append((parser.get_entry(0).full_path, next(entries).entry_id))

    monkeypatch.setattr(warnings, "showwarning", hook)

    # On a thread, so that a hook waiting for the parser's lock fails the test.
    def read():
        parser.get_entry(3)
        for _ in range(3):
            next(entries)

    thread = threading.Thread(target=read, daemon=True)
    thread.start()
    thread.join(timeout=30)
    assert not thread.is_alive(), "the warnings hook is waiting for the parser"
    # Once for `get_entry(3)`, and once when the iterator reads entry 3.
    assert seen == [("$MFT", 0), ("$MFT", 4)]


def test_every_logged_warning_is_sent_when_one_is_an_error(sample_mft: Path):
    # Both sectors of entry 3 fail their fixup check, which logs a warning each.
    data = bytearray(sample_mft.read_bytes()[: 16 * ENTRY_SIZE])
    data[3 * ENTRY_SIZE + 510] ^= 0xFF
    data[3 * ENTRY_SIZE + 1022] ^= 0xFF
    parser = PyMftParser(io.BytesIO(bytes(data)))

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        parser.get_entry(3)
    assert ["stride_number: 0" in str(w.message) for w in caught] == [True, False]

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        warnings.filterwarnings("error", message=".*stride_number: 0")
        with pytest.raises(UserWarning, match="stride_number: 0"):
            parser.get_entry(3)
    # The second one was still sent.
    assert ["stride_number: 1" in str(w.message) for w in caught] == [True]


@pytest.mark.filterwarnings("error::UserWarning")
@pytest.mark.parametrize("bad_entry", [0, 1])
def test_csv_header_survives_a_row_lost_to_a_warning(sample_mft: Path, bad_entry: int):
    data = sample_mft.read_bytes()[: 16 * ENTRY_SIZE]
    expected = list(PyMftParser(io.BytesIO(data)).entries_csv())
    header, first_row = expected[0].splitlines(keepends=True)
    expected[0] = first_row

    data = bytearray(data)
    data[bad_entry * ENTRY_SIZE + 510] ^= 0xFF
    rows = PyMftParser(io.BytesIO(bytes(data))).entries_csv()
    seen = []
    for entry_id in range(16):
        if entry_id == bad_entry:
            with pytest.raises(UserWarning, match="fixup bytes are not equal"):
                next(rows)
        else:
            seen.append(next(rows))

    # The row of the entry that warned isn't returned. The header comes once, with the first row
    # that is.
    del expected[bad_entry]
    expected[0] = header + expected[0]
    assert seen == expected


@pytest.mark.parametrize("method", ["get_entry", "data_streams"])
@pytest.mark.parametrize("entry_id", [2**63, 2**64, -(2**63) - 1])
def test_get_entry_with_a_huge_number_is_an_index_error(
    sample_mft: Path, entry_id: int, method: str
):
    with pytest.raises(IndexError, match="out of range"):
        getattr(PyMftParser(str(sample_mft)), method)(entry_id)


@pytest.mark.parametrize("method", ["get_entry", "data_streams"])
@pytest.mark.parametrize("entry_id", [1.0, "1", None])
def test_get_entry_needs_an_integer(sample_mft: Path, entry_id, method: str):
    with pytest.raises(TypeError):
        getattr(PyMftParser(str(sample_mft)), method)(entry_id)


def test_parser_is_iterable_not_an_iterator(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))
    assert isinstance(parser, collections.abc.Iterable)
    assert not isinstance(parser, collections.abc.Iterator)
    with pytest.raises(TypeError, match="not an iterator"):
        next(parser)
    assert next(iter(parser)).entry_id == 0


def test_reprs(sample_mft: Path):
    parser = PyMftParser(str(sample_mft), skip_errors=True)
    assert repr(parser) == "<PyMftParser number_of_entries=13088 skip_errors=True>"
    entry = parser.get_entry(11)
    assert repr(entry) == "<PyMftEntry entry_id=11 sequence=11 full_path='$Extend'>"
    assert [repr(a) for a in entry.attributes()][1:3] == [
        "<PyMftAttribute type_name='FileName' name='' is_resident=True>",
        "<PyMftAttribute type_name='IndexRoot' name='$I30' is_resident=True>",
    ]


def test_entries_compare_by_record(sample_mft: Path):
    parser = PyMftParser(str(sample_mft))
    entry = parser.get_entry(5)
    with open(sample_mft, "rb") as m:
        same = [parser.get_entry(5), next(itertools.islice(parser.entries(), 5, None)),
                PyMftParser(m).get_entry(5)]
    for other in same:
        assert other is not entry
        assert other == entry
        assert hash(other) == hash(entry)
    assert entry != parser.get_entry(6)
    assert entry != 5
    assert len({entry, *same, parser.get_entry(6)}) == 2

    # The same number, after the record changed.
    data = bytearray(sample_mft.read_bytes()[: 16 * ENTRY_SIZE])
    data[5 * ENTRY_SIZE + 8] ^= 0xFF  # In the $LogFile sequence number.
    assert PyMftParser(io.BytesIO(bytes(data))).get_entry(5) != entry


def test_attributes_are_read_only(sample_mft: Path):
    entry = entry_by_id(sample_mft, 5)
    with pytest.raises(AttributeError):
        entry.entry_id = 6
    with pytest.raises(AttributeError):
        next(entry.attributes()).name = "x"


def test_version():
    assert mft.__version__ == importlib.metadata.version("mft")


def test_full_path_of_a_record_without_a_name(sample_mft: Path):
    # A base record without a $FILE_NAME: `[UNKNOWN]` here, an empty FullPath in the CSV.
    parser = PyMftParser(str(sample_mft))
    rows = csv.DictReader(io.StringIO(b"".join(parser.entries_csv()).decode()))
    unnamed = [int(row["EntryId"]) for row in rows if row["FullPath"] == ""]
    assert unnamed
    assert {parser.get_entry(n).full_path for n in unnamed} == {"[UNKNOWN]"}
