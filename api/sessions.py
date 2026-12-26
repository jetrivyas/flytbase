from __future__ import annotations

import re
import threading
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any

from pipeline.memory import EntityMemory
from pipeline.query_agent import QueryAgent
from pipeline.rules import RulesEngine
from pipeline.tracker import Tracker
from pipeline.video_scan import VideoScan
from storage.db import Database
from storage.index import FrameIndex

SESSION_ID = re.compile(r"[A-Za-z0-9-]{8,64}")
DEFAULT_SESSION = "default"


class Session:
    """One visitor's private copy of the agent: database, memory, rules, index and Q&A."""

    def __init__(self, db_path: Path, property_cfg: dict[str, Any], property_tz: str) -> None:
        self.db = Database(db_path)
        self.memory = EntityMemory(db=self.db, property_tz=property_tz)
        self.rules = RulesEngine(db=self.db, property_cfg=property_cfg)
        self.index = FrameIndex(db=self.db, property_tz=property_tz)
        self.agent = QueryAgent(db=self.db, index=self.index, property_tz=property_tz)
        self.lock = threading.Lock()
        self.scenario = self.db.get_meta("scenario") or ""  # empty means "never loaded"
        self.tracker = Tracker(max_misses=2, max_center_gap=1.5)  # uploaded frames arrive seconds apart
        self.upload_id = uuid.uuid4().hex[:8]
        self.summary_cache: tuple[str, dict[str, Any]] | None = None
        self.scan: VideoScan | None = None  # outlives reset(), so a scan can be judged again at another time

    def reset(self, scenario: str) -> None:
        self.db.reset_all()
        self.db.set_meta("scenario", scenario)
        self.scenario = scenario
        self.agent.previous_plan = None
        self.tracker = Tracker(max_misses=2, max_center_gap=1.5)
        self.upload_id = uuid.uuid4().hex[:8]
        self.summary_cache = None


class SessionStore:
    """Keeps the most recent sessions so reviewers cannot overwrite each other's replay."""

    def __init__(self, db_path: Path, property_cfg: dict[str, Any], property_tz: str, max_sessions: int = 24) -> None:
        self.db_path = db_path
        self.property_cfg = property_cfg
        self.property_tz = property_tz
        self.max_sessions = max_sessions
        self._sessions: OrderedDict[str, Session] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, raw_id: str | None) -> Session:
        """Return the caller's session. Anything that is not a well-formed id shares the default one."""
        key = raw_id if raw_id and SESSION_ID.fullmatch(raw_id) else DEFAULT_SESSION
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                path = self.db_path if key == DEFAULT_SESSION else self.db_path.with_name(f"session-{uuid.uuid4().hex}.db")
                session = Session(path, self.property_cfg, self.property_tz)
                self._sessions[key] = session
            self._sessions.move_to_end(key)
            if len(self._sessions) > self.max_sessions:
                self._evict_oldest()
            return session

    def _evict_oldest(self) -> None:
        for key, session in self._sessions.items():
            if key != DEFAULT_SESSION and not session.lock.locked():
                del self._sessions[key]
                self._discard(session)
                return

    @staticmethod
    def _discard(session: Session) -> None:
        session.db.close()
        for suffix in ("", "-wal", "-shm"):
            Path(f"{session.db.db_path}{suffix}").unlink(missing_ok=True)

    def close(self) -> None:
        """Delete visitors' session files. The default database is kept so it survives a restart."""
        with self._lock:
            for key, session in self._sessions.items():
                if key == DEFAULT_SESSION:
                    session.db.close()
                else:
                    self._discard(session)
            self._sessions.clear()
