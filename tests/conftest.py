import datetime as dt
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]


class World:
    """A source, a target and a state dir, plus shortcuts to plan and apply."""

    def __init__(self, root):
        self.root, self.src, self.dst = root, root / "src", root / "dst"
        self.src.mkdir()
        self.dst.mkdir()
        self.now = dt.datetime(2026, 12, 25, 12)
        self.config = {"dry_run": False, "min_age_minutes": 0, "mode": "copy", "state_dir": str(root / "state"),
                       "job": [{"name": "phone", "source": str(self.src), "target": str(self.dst)}]}

    @property
    def settings(self):
        from spo.config import load
        return load(self.config)

    def plan(self):
        from spo.apply import State
        from spo.planner import build_plan
        s = self.settings
        with State(s.state_dir) as state:
            return build_plan(s.jobs[0], s, self.now, state.is_done)

    def placed(self):
        """source path -> target path, both relative ('' = already in the target)."""
        return {str(a.source.relative_to(self.src)): str(a.target.relative_to(self.dst)) if a.target else ""
                for a in self.plan().actions}

    def run(self):
        from spo.apply import State, apply_plan
        from spo.planner import build_plan
        s = self.settings
        with State(s.state_dir) as state:
            plan = build_plan(s.jobs[0], s, self.now, state.is_done)
            return apply_plan(plan, s.jobs[0].mode, state)

    def tree(self, root=None):
        root = root or self.dst
        return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)
