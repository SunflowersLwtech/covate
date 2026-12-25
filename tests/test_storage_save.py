"""save_json_file: the one function every stored file (sessions, their index, project meta) is written with.

It writes a temporary file next to the target and swaps it in, so the target is either the
old file or the new one, never one cut short. On Windows the swap is refused while another
process has the target open; it is tried again briefly, then the file is written in place.
"""

import errno
import json
import os

import pytest

from covate.storage import serializers
from covate.storage.serializers import save_json_file


def files_in(folder):
    return sorted(os.listdir(folder))


@pytest.fixture
def folder(tmp_path):
    """A folder of its own: tmp_path also holds the config dir conftest makes."""
    made = tmp_path / "sessions"
    made.mkdir()
    return made


def test_a_save_that_fails_part_way_leaves_the_old_file_whole(folder):
    target = folder / "index.json"
    save_json_file(target, {"sessions": ["kept"]})
    before = target.read_bytes()

    # The encoder writes "new" before it reaches the object it cannot serialize, as a
    # process killed mid-write would have.
    with pytest.raises(TypeError):
        save_json_file(target, {"sessions": ["new", object()]})

    assert target.read_bytes() == before
    assert files_in(folder) == ["index.json"]


def test_a_disk_that_fills_up_part_way_leaves_the_old_file_whole(folder, monkeypatch):
    """Only a refused swap falls back to writing in place: that would cut the old file short here."""
    target = folder / "index.json"
    save_json_file(target, {"sessions": ["kept"]})
    before = target.read_bytes()

    def disk_full(data, f, pretty):
        f.write('{"sessions": ["ne')
        f.flush()
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(serializers, "_dump", disk_full)
    with pytest.raises(OSError):
        save_json_file(target, {"sessions": ["new"]})

    assert target.read_bytes() == before
    assert files_in(folder) == ["index.json"]


def test_a_save_over_a_file_a_reader_holds_open_lands(folder):
    """On Windows the swap is refused for as long as the reader holds the file."""
    target = folder / "index.json"
    save_json_file(target, {"n": 1})

    with open(target, encoding="utf-8"):
        save_json_file(target, {"n": 2})

    assert json.loads(target.read_text(encoding="utf-8")) == {"n": 2}
    assert files_in(folder) == ["index.json"]


@pytest.fixture
def no_wait(monkeypatch):
    monkeypatch.setattr(serializers, "_REPLACE_RETRY_DELAYS", (0, 0))


def test_a_swap_refused_for_a_moment_is_tried_again(folder, monkeypatch, no_wait):
    target = folder / "index.json"
    save_json_file(target, {"n": 1})
    real_replace = os.replace
    tries = []

    def busy_once(source, destination):
        tries.append(destination)
        if len(tries) == 1:
            raise PermissionError(13, "Access is denied")
        real_replace(source, destination)

    monkeypatch.setattr(serializers.os, "replace", busy_once)
    save_json_file(target, {"n": 2})

    assert len(tries) == 2
    assert json.loads(target.read_text(encoding="utf-8")) == {"n": 2}
    assert files_in(folder) == ["index.json"]


def test_a_swap_refused_every_time_writes_the_file_in_place(folder, monkeypatch, no_wait):
    target = folder / "index.json"
    save_json_file(target, {"n": 1})
    tries = []

    def busy(source, destination):
        tries.append(destination)
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(serializers.os, "replace", busy)
    save_json_file(target, {"n": 2})

    assert len(tries) == 3  # the first try and one more per delay
    assert json.loads(target.read_text(encoding="utf-8")) == {"n": 2}
    assert files_in(folder) == ["index.json"]
