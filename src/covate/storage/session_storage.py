"""
Session Storage Manager
=======================

Manages persistence of learning sessions to disk.
Sessions are stored in {project}/.mcp-sidecar/sessions/
"""

from datetime import datetime
from pathlib import Path
from typing import Any

from ..debug import server_debug_log as debug_log
from .path_resolver import get_storage_path
from .serializers import save_json_file, load_json_file
from .project_meta import ProjectMetaManager

_TOTALS = ("total_sessions", "total_quiz_score", "total_time_spent")


def _is_number(value: Any) -> bool:
    """Whether value is a number as covate writes one: not a bool, which JSON writes as true/false."""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _number(value: Any) -> int | float:
    """A score or time from the index, 0 if it is not a number (an index edited by hand)."""
    return value if _is_number(value) else 0


class SessionStorageManager:
    """
    Manages learning session persistence.
    
    Storage structure:
    {project}/.mcp-sidecar/sessions/
    ├── index.json              # Session index for quick lookup
    ├── 20260118_abc123.json    # Individual session files
    └── 20260118_def456.json
    """
    
    def __init__(self, project_directory: str):
        """
        Initialize the session storage manager.
        
        Args:
            project_directory: The project root directory
        """
        self.project_directory = Path(project_directory).resolve()
        self.storage_dir = get_storage_path(
            project_directory=str(self.project_directory),
            storage_type="sessions",
            use_global=False,
        )
        self.index_file = self.storage_dir / "index.json"
        
        # Ensure storage directory exists
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        
        # Load or create index
        self._index = self._load_index()
        
        debug_log(f"Session storage initialized at: {self.storage_dir}")
    
    def _load_index(self) -> dict[str, Any]:
        """Load the session index, rebuild it if it cannot be read or used, or create a new one."""
        data = load_json_file(self.index_file)
        if (
            isinstance(data, dict)
            and isinstance(data.get("sessions"), list)
            and isinstance(data.get("statistics"), dict)
            and all(self._names_a_session(entry) for entry in data["sessions"])
        ):
            if not all(_is_number(data["statistics"].get(key)) for key in _TOTALS):
                # A total missing or not a number (edited by hand or by another tool): every
                # save adds to them and every delete takes from them, so the next one would
                # stop part-way, after writing or deleting the session file. Counted again from
                # the entries, in memory, as the rebuild below is: the next save writes them.
                data["statistics"].update(self._totals(data["sessions"]))
                debug_log(f"Recounted the totals in {self.index_file}: {data['statistics']}")
            return data
        if self.index_file.exists():
            # Cut short by a process killed mid-write, not an index at all, or listing a session
            # in a shape covate never writes (edited by hand or by another tool). Starting empty
            # would hide every session saved before it (covate sync would find nothing to
            # send) and the next save would write an index listing only the new one, while
            # their files are all still here. Rebuilt in memory: the next save writes it.
            index, stats = self._index_from_session_files(datetime.now().isoformat())
            debug_log(f"Could not use {self.index_file}; rebuilt the index from the session files: {stats}")
            return index

        return {
            "version": 1,
            "created_at": datetime.now().isoformat(),
            "sessions": [],
            "statistics": {
                "total_sessions": 0,
                "total_quiz_score": 0,
                "total_time_spent": 0,
            },
        }
    
    def _save_index(self) -> None:
        """Save the session index."""
        self._index["updated_at"] = datetime.now().isoformat()
        save_json_file(self.index_file, self._index)
    
    def save_session(
        self,
        session_id: str,
        session_data: dict[str, Any],
        quiz_score: int = 0,
        time_spent: float = 0,
        answers: list[Any] | None = None,
    ) -> str:
        """
        Save a completed learning session.
        
        Args:
            session_id: Unique session identifier
            session_data: Session data from LearningSession.get_session_data()
            quiz_score: Quiz score achieved
            time_spent: Time spent in seconds
            answers: Optional quiz answers
            
        Returns:
            Path to saved session file
        """
        timestamp = datetime.now()
        
        # Build session record
        record = {
            "session_id": session_id,
            "saved_at": timestamp.isoformat(),
            "project_directory": str(self.project_directory),
            "summary": session_data.get("summary", ""),
            "reasoning": session_data.get("reasoning", {}),
            "quizzes": session_data.get("quizzes", []),
            "focus_areas": session_data.get("focus_areas", []),
            "results": {
                "quiz_score": quiz_score,
                "time_spent": time_spent,
                "answers": answers or [],
            },
            "metadata": {
                "created_at": session_data.get("created_at", timestamp.isoformat()),
                "completed_at": timestamp.isoformat(),
            },
        }
        
        # Generate filename
        date_str = timestamp.strftime("%Y%m%d")
        short_id = session_id.split("_")[-1] if "_" in session_id else session_id[:8]
        filename = f"{date_str}_{short_id}.json"
        session_file = self.storage_dir / filename
        
        # Save session file
        save_json_file(session_file, record)
        
        # Update index with compact keys for token savings
        # Keys: sid=session_id, fn=filename, ts=saved_at, qs=quiz_score, t=time_spent, sp=summary_preview
        index_entry = {
            "sid": session_id,
            "fn": filename,
            "ts": timestamp.isoformat(),
            "qs": quiz_score,
            "t": time_spent,
            "sp": session_data.get("summary", "")[:50],  # Reduced preview length
        }
        self._index["sessions"].append(index_entry)
        
        # Update statistics
        stats = self._index["statistics"]
        stats["total_sessions"] += 1
        stats["total_quiz_score"] += quiz_score
        stats["total_time_spent"] += time_spent
        
        self._save_index()
        
        # Update project metadata
        try:
            meta_manager = ProjectMetaManager(str(self.project_directory))
            meta_manager.record_learning_session(session_id, quiz_score, time_spent)
        except Exception as e:
            debug_log(f"Failed to update project meta: {e}")
        
        debug_log(f"Session saved: {filename}")
        return str(session_file)
    
    def _get_entry_field(self, entry: dict, field: str, short: str, default: Any = None) -> Any:
        """Get field from entry, supporting both old and new key formats."""
        return entry.get(short) or entry.get(field, default)

    def _names_a_session(self, entry: Any) -> bool:
        """Whether an index entry gives a session's id and file name as text, as covate writes them.

        Every reader of the index takes both from each entry (load, list, delete, covate sync):
        an entry that is not an object, or whose file name is a number, a list or missing,
        stopped them, or left that session out of covate sync without a word.
        """
        if not isinstance(entry, dict):
            return False
        session_id = self._get_entry_field(entry, "session_id", "sid")
        filename = self._get_entry_field(entry, "filename", "fn")
        return isinstance(session_id, str) and session_id != "" and isinstance(filename, str) and filename != ""

    def load_session(self, session_id: str) -> dict[str, Any] | None:
        """
        Load a session by ID.

        Args:
            session_id: The session ID to load

        Returns:
            Session data, or None if not found or its file cannot be read
        """
        # Find in index (supports both old "session_id" and new "sid" keys)
        for entry in self._index["sessions"]:
            entry_sid = self._get_entry_field(entry, "session_id", "sid")
            if entry_sid == session_id:
                filename = self._get_entry_field(entry, "filename", "fn")
                session_file = self.storage_dir / filename
                data = load_json_file(session_file)
                # A file holding valid JSON that is not an object is no session record either.
                return data if isinstance(data, dict) else None

        return None
    
    def list_sessions(self, limit: int = 50) -> list[dict[str, Any]]:
        """
        List recent sessions.

        Args:
            limit: Maximum number of sessions to return

        Returns:
            List of session index entries (most recent first), normalized to full keys
        """
        sessions = self._index["sessions"][-limit:]
        sessions.reverse()  # Most recent first

        # Normalize to full keys for backward compatibility in API responses
        normalized = []
        for entry in sessions:
            normalized.append({
                "session_id": self._get_entry_field(entry, "session_id", "sid"),
                "filename": self._get_entry_field(entry, "filename", "fn"),
                "saved_at": self._get_entry_field(entry, "saved_at", "ts"),
                "quiz_score": self._get_entry_field(entry, "quiz_score", "qs", 0),
                "time_spent": self._get_entry_field(entry, "time_spent", "t", 0),
                "summary_preview": self._get_entry_field(entry, "summary_preview", "sp", ""),
            })
        return normalized
    
    def get_session_by_date(self, date: str) -> list[dict[str, Any]]:
        """
        Get all sessions for a specific date.

        Args:
            date: Date string in YYYYMMDD format

        Returns:
            List of sessions for that date (normalized keys)
        """
        results = []
        for entry in self._index["sessions"]:
            filename = self._get_entry_field(entry, "filename", "fn", "")
            if filename.startswith(date):
                results.append({
                    "session_id": self._get_entry_field(entry, "session_id", "sid"),
                    "filename": filename,
                    "saved_at": self._get_entry_field(entry, "saved_at", "ts"),
                    "quiz_score": self._get_entry_field(entry, "quiz_score", "qs", 0),
                    "time_spent": self._get_entry_field(entry, "time_spent", "t", 0),
                    "summary_preview": self._get_entry_field(entry, "summary_preview", "sp", ""),
                })
        return results
    
    def get_statistics(self) -> dict[str, Any]:
        """Get session statistics."""
        stats = self._index["statistics"].copy()
        
        # Calculate averages
        total = stats["total_sessions"]
        if total > 0:
            stats["average_score"] = stats["total_quiz_score"] / total
            stats["average_time"] = stats["total_time_spent"] / total
        else:
            stats["average_score"] = 0
            stats["average_time"] = 0
        
        return stats
    
    def delete_session(self, session_id: str) -> bool:
        """
        Delete a session.

        Args:
            session_id: The session ID to delete

        Returns:
            True if deleted, False if not found
        """
        for i, entry in enumerate(self._index["sessions"]):
            entry_sid = self._get_entry_field(entry, "session_id", "sid")
            if entry_sid == session_id:
                # What comes off the totals (support both key formats), worked out before the
                # file is removed: a score or time that is not a number counts as 0.
                quiz_score = _number(self._get_entry_field(entry, "quiz_score", "qs", 0))
                time_spent = _number(self._get_entry_field(entry, "time_spent", "t", 0))

                # Remove file
                filename = self._get_entry_field(entry, "filename", "fn")
                session_file = self.storage_dir / filename
                if session_file.exists():
                    session_file.unlink()

                # Update statistics
                stats = self._index["statistics"]
                stats["total_sessions"] -= 1
                stats["total_quiz_score"] -= quiz_score
                stats["total_time_spent"] -= time_spent

                # Remove from index
                self._index["sessions"].pop(i)
                self._save_index()

                debug_log(f"Session deleted: {session_id}")
                return True

        return False
    
    def cleanup_old_sessions(self, max_sessions: int = 100) -> int:
        """
        Remove old sessions if exceeding max limit.

        Args:
            max_sessions: Maximum number of sessions to keep

        Returns:
            Number of sessions deleted
        """
        sessions = self._index["sessions"]
        if len(sessions) <= max_sessions:
            return 0

        # Remove oldest sessions
        to_delete = sessions[:-max_sessions]
        deleted = 0

        for entry in to_delete:
            filename = self._get_entry_field(entry, "filename", "fn")
            session_file = self.storage_dir / filename
            if session_file.exists():
                session_file.unlink()
            deleted += 1

        # Update index
        self._index["sessions"] = sessions[-max_sessions:]
        self._save_index()

        debug_log(f"Cleaned up {deleted} old sessions")
        return deleted
    
    def export_sessions(self, output_path: Path | str) -> int:
        """
        Export all sessions to a single JSON file.

        Args:
            output_path: Path to output file

        Returns:
            Number of sessions exported
        """
        output_path = Path(output_path)

        all_sessions = []
        for entry in self._index["sessions"]:
            filename = self._get_entry_field(entry, "filename", "fn")
            session_file = self.storage_dir / filename
            data = load_json_file(session_file)
            if data:
                all_sessions.append(data)

        export_data = {
            "version": 1,
            "exported_at": datetime.now().isoformat(),
            "project_directory": str(self.project_directory),
            "statistics": self.get_statistics(),
            "sessions": all_sessions,
        }

        save_json_file(output_path, export_data, pretty=True)  # Export uses pretty for readability
        debug_log(f"Exported {len(all_sessions)} sessions to: {output_path}")

        return len(all_sessions)

    def rebuild_index(self) -> dict[str, int]:
        """
        Rebuild the session index from session files (Progressive Disclosure).

        This is useful when:
        - Index is corrupted or lost
        - Migrating to a new index format
        - Recalculating statistics

        Returns:
            dict with rebuild statistics
        """
        debug_log("Rebuilding session index from session files...")

        self._index, stats = self._index_from_session_files(
            self._index.get("created_at", datetime.now().isoformat())
        )
        self._save_index()

        debug_log(f"Session index rebuilt: {stats}")
        return stats

    def _index_from_session_files(self, created_at: str) -> tuple[dict[str, Any], dict[str, int]]:
        """An index of the session files in the folder, and how many of them it could read."""
        # Find all session files. Not the "._<name>" files macOS writes next to files on a
        # volume that cannot hold their extended attributes (exFAT, SMB): no session is in one.
        session_files = list(self.storage_dir.glob("*.json"))
        session_files = [f for f in session_files if f.name != "index.json" and not f.name.startswith("._")]

        # Reset index
        new_index = {
            "version": 1,
            "created_at": created_at,
            "rebuilt_at": datetime.now().isoformat(),
            "sessions": [],
            "statistics": {
                "total_sessions": 0,
                "total_quiz_score": 0,
                "total_time_spent": 0,
            },
        }

        stats = {"sessions": 0, "errors": 0}

        for session_file in sorted(session_files):
            listed = False
            try:
                data = load_json_file(session_file)
                if not data:
                    stats["errors"] += 1
                    self._list_unreadable(new_index, session_file)
                    continue

                session_id = data.get("session_id")
                if not isinstance(session_id, str) or session_id.strip() == "":
                    # Missing, null, empty, only spaces or not text (edited by hand or by
                    # another tool), the ids covate sync does not send (platform_sync._map_session):
                    # listed by its file name, as an unreadable file is, so this index names
                    # every session and is used as written next time instead of rebuilt.
                    session_id = session_file.stem
                results = data.get("results", {})
                quiz_score = results.get("quiz_score", 0)
                time_spent = results.get("time_spent", 0)

                # Add compact index entry
                new_index["sessions"].append({
                    "sid": session_id,
                    "fn": session_file.name,
                    "ts": data.get("saved_at", ""),
                    "qs": quiz_score,
                    "t": time_spent,
                    "sp": data.get("summary", "")[:50],
                })
                listed = True

                # Update statistics
                new_index["statistics"]["total_sessions"] += 1
                new_index["statistics"]["total_quiz_score"] += quiz_score
                new_index["statistics"]["total_time_spent"] += time_spent
                stats["sessions"] += 1

            except Exception as e:
                debug_log(f"Error reading session file {session_file}: {e}")
                stats["errors"] += 1
                if not listed:
                    self._list_unreadable(new_index, session_file)

        # Oldest first, the order saves append in (list_sessions reads the end as the most
        # recent). File names begin with the day only, so they do not give that order.
        new_index["sessions"].sort(key=lambda entry: entry["ts"] if isinstance(entry["ts"], str) else "")

        return new_index, stats

    @staticmethod
    def _list_unreadable(index: dict[str, Any], session_file: Path) -> None:
        """List a session file that cannot be read, as the index that could not be read did.

        covate sync then counts it as a session it could not read, and the next save keeps
        it in the index. Placed by the file's last change, which is when it was saved.
        """
        try:
            saved_at = datetime.fromtimestamp(session_file.stat().st_mtime).isoformat(timespec="microseconds")
        except OSError:
            return  # gone since the folder was listed
        index["sessions"].append({"sid": session_file.stem, "fn": session_file.name, "ts": saved_at, "qs": 0, "t": 0, "sp": ""})
        index["statistics"]["total_sessions"] += 1

    def recalculate_statistics(self) -> dict[str, Any]:
        """
        Recalculate statistics from index entries (Progressive Disclosure).

        Faster than rebuild_index() when index entries are intact.

        Returns:
            Updated statistics
        """
        self._index["statistics"] = self._totals(self._index["sessions"])

        self._save_index()
        debug_log(f"Statistics recalculated: {self._index['statistics']}")
        return self._index["statistics"]

    def _totals(self, sessions: list[dict[str, Any]]) -> dict[str, Any]:
        """The totals of these index entries; a score or time that is not a number counts as 0."""
        return {
            "total_sessions": len(sessions),
            "total_quiz_score": sum(_number(self._get_entry_field(entry, "quiz_score", "qs", 0)) for entry in sessions),
            "total_time_spent": sum(_number(self._get_entry_field(entry, "time_spent", "t", 0)) for entry in sessions),
        }
