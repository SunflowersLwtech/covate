"""
Serializers
===========

JSON serialization and deserialization utilities for storage.
Handles sessions, debug records, and metadata.
"""

import contextlib
import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from ..debug import server_debug_log as debug_log

# How long save_json_file waits between tries at swapping its file in while Windows
# refuses (another process has the file open), before it writes in place instead.
_REPLACE_RETRY_DELAYS = (0.01, 0.02, 0.05, 0.1, 0.2)


class DateTimeEncoder(json.JSONEncoder):
    """Custom JSON encoder that handles datetime objects."""

    def default(self, obj: Any) -> Any:
        if isinstance(obj, datetime):
            return obj.isoformat()
        if isinstance(obj, Path):
            return str(obj)
        return super().default(obj)


def serialize_to_json(data: dict[str, Any], pretty: bool = False) -> str:
    """
    Serialize data to JSON string.

    Args:
        data: Data to serialize
        pretty: If True, format with indentation (default: False for compactness)

    Returns:
        JSON string
    """
    indent = 2 if pretty else None
    return json.dumps(
        data,
        cls=DateTimeEncoder,
        ensure_ascii=False,
        indent=indent,
    )


def deserialize_from_json(json_str: str) -> dict[str, Any]:
    """
    Deserialize JSON string to data.

    Args:
        json_str: JSON string to parse

    Returns:
        Parsed data dictionary

    Raises:
        json.JSONDecodeError: If JSON is invalid
    """
    return json.loads(json_str)


def save_json_file(
    file_path: Path | str,
    data: dict[str, Any],
    pretty: bool = False,
) -> None:
    """
    Save data to a JSON file.

    Args:
        file_path: Path to save the file
        data: Data to save
        pretty: If True, format with indentation (default: False for compactness)
    """
    file_path = Path(file_path)
    file_path.parent.mkdir(parents=True, exist_ok=True)

    # Write a temporary file next to it and swap that in, so a process killed mid-write
    # (or data that fails to serialize part-way) leaves the old file whole, not one cut
    # short. The name is unique per call and does not end in .json, so nothing listing the
    # folder's .json files picks it up. Not tempfile.mkstemp: its 0600 mode would replace
    # the file's usual one.
    tmp_path = file_path.with_name(f".{file_path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp_path, "x", encoding="utf-8") as f:
            _dump(data, f, pretty)
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp_path, file_path)
    except PermissionError as e:
        # Windows still refuses the swap while a reader keeps the file open, and a folder
        # can refuse new files while the ones in it stay writable: write in place then,
        # as every save did before.
        _discard(tmp_path)
        debug_log(f"Could not swap in {file_path} ({e}); writing it in place")
        with open(file_path, "w", encoding="utf-8") as f:
            _dump(data, f, pretty)
    except BaseException:
        _discard(tmp_path)
        raise

    debug_log(f"Saved JSON file: {file_path}")


def _dump(data: Any, f: Any, pretty: bool) -> None:
    json.dump(
        data,
        f,
        cls=DateTimeEncoder,
        ensure_ascii=False,
        indent=2 if pretty else None,
    )


def _replace(source: Path, target: Path) -> None:
    """os.replace, tried again for a moment while Windows refuses it with PermissionError.

    Windows will not replace a file another process has open without delete sharing, which
    Python's open() does not ask for: covate sync or the dashboard reading the index at
    that instant is enough.
    """
    for delay in _REPLACE_RETRY_DELAYS:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(delay)
    os.replace(source, target)


def _discard(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)


def load_json_file(file_path: Path | str) -> dict[str, Any] | None:
    """
    Load data from a JSON file.

    Args:
        file_path: Path to the JSON file

    Returns:
        Loaded data, or None if the file doesn't exist or cannot be read
    """
    file_path = Path(file_path)

    if not file_path.exists():
        return None

    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except ValueError as e:
        # Bad JSON, or bytes that are not UTF-8: a file cut inside a multi-byte character by
        # a process killed mid-write (saves wrote in place before they swapped files in, and
        # still do when Windows refuses the swap).
        debug_log(f"Error parsing JSON file {file_path}: {e}")
        return None
    except RecursionError as e:
        # Nested deeper than the json module reads. covate writes a few levels; a file edited
        # by hand or written by another tool can hold more.
        debug_log(f"Error parsing JSON file {file_path}: {e}")
        return None
    except OSError as e:
        debug_log(f"Error reading file {file_path}: {e}")
        return None


def serialize_session(session_data: dict[str, Any]) -> dict[str, Any]:
    """
    Serialize a session for storage.

    Converts internal session data to storage format.

    Args:
        session_data: Session data to serialize

    Returns:
        Serialized session data
    """
    serialized = {
        "version": 1,
        "serialized_at": datetime.now().isoformat(),
    }

    # Copy all session fields
    for key, value in session_data.items():
        if isinstance(value, datetime):
            serialized[key] = value.isoformat()
        elif isinstance(value, Path):
            serialized[key] = str(value)
        else:
            serialized[key] = value

    return serialized


def deserialize_session(data: dict[str, Any]) -> dict[str, Any]:
    """
    Deserialize a session from storage.

    Converts storage format back to internal format.

    Args:
        data: Stored session data

    Returns:
        Deserialized session data
    """
    # Remove metadata fields
    result = {}
    for key, value in data.items():
        if key in ("version", "serialized_at"):
            continue
        result[key] = value

    return result


def merge_data(
    existing: dict[str, Any],
    new: dict[str, Any],
    overwrite: bool = True,
) -> dict[str, Any]:
    """
    Merge two data dictionaries.

    Args:
        existing: Existing data
        new: New data to merge
        overwrite: If True, new values overwrite existing

    Returns:
        Merged data
    """
    result = existing.copy()

    for key, value in new.items():
        if key not in result or overwrite:
            result[key] = value
        elif isinstance(result[key], dict) and isinstance(value, dict):
            # Recursively merge dicts
            result[key] = merge_data(result[key], value, overwrite)
        elif isinstance(result[key], list) and isinstance(value, list):
            # Extend lists
            result[key] = result[key] + value

    return result
