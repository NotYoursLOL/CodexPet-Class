import datetime as dt
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import task_progress as steps
import timing_model as model


class ParallelProgress(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(model.SCHEMA)
        self.root = self.turn("root", "main", 1000)
        steps.set_steps(self.db, "main", 0, 0,
                        [("inspect", 2), ("edit", 3), ("finish", 1)], "code", 300)

    def turn(self, session, key, start, parent=None):
        t = dict(id=key, session=session, project="app", start=start, last=start,
                 waited=0, wait=None, phase="start", marks={"start": 0}, trigger="composer")
        if parent:
            t.update(parent_session=parent["session"], parent_turn=parent["id"], trigger="subagent")
        return t

    def test_parallel_critical_path_parent_clock_and_unrelated_session(self):
        a = self.turn("one", "a", 1010, self.root)
        b = self.turn("two", "b", 1010, self.root)
        other = self.turn("separate", "new", 1010)
        steps.set_steps(self.db, "a", 0, 0, [("build", 2)], "code", 180)
        steps.set_steps(self.db, "b", 0, 0, [("test", 2)], "code", 140)
        live = model.live_roots(self.db, [a, other, b, self.root], 1020, {})
        self.assertEqual(set(live), {"root", "separate"})
        row = live["root"]
        self.assertEqual((row["start"], row["active"], row["workers"]), (1000, 20, 2))
        self.assertEqual((row["done"], row["total"], row["phase"]), (0, 3, "step:0:inspect"))
        # max(parent 80, child A 170, child B 130) + 150 edit + 50 finish.
        self.assertEqual((row["mid"], row["total_seconds"], row["percent"]), (370, 390, 5))
        self.assertEqual(self.db.execute("SELECT count(*) FROM predictions").fetchone()[0], 2)
        self.assertEqual(model.live_roots(self.db, [a, b], 1020, {}), {})
        a["parent_turn"] = "older-turn"
        self.assertEqual(model.live_roots(self.db, [self.root, a], 1020, {})["root"]["mid"], 280)

    def test_nested_branch_and_finish_budget(self):
        a = self.turn("one", "a", 1000, self.root)
        b = self.turn("nested", "b", 1000, a)
        steps.set_steps(self.db, "a", 0, 0, [("edit", 1), ("test", 1)], "code", 100)
        steps.set_steps(self.db, "b", 0, 0, [("test", 1)], "code", 180)
        row = model.live_roots(self.db, [b, a, self.root], 1010, {})["root"]
        self.assertEqual((row["workers"], row["mid"]), (2, 170 + 50 + 200))
        steps.set_steps(self.db, "main", 10, 2, None)
        row = model.live_roots(self.db, [a, b, self.root], 1010, {})["root"]
        self.assertEqual(row["mid"], 170 + 50 + 50)

    def test_spawn_and_completion_adjust_gradually_and_wait_freezes(self):
        active = [self.root]
        live = model.live_roots(self.db, active, 1020, {})
        worker = self.turn("agent", "job", 1020, self.root)
        steps.set_steps(self.db, "job", 0, 0, [("test", 1)], "code", 1200)
        after = model.live_roots(self.db, active + [worker], 1025, live)
        self.assertTrue(0 < after["root"]["parallel_seconds"] <= 15)
        self.root["wait"] = 1025
        paused = model.live_roots(self.db, active + [worker], 1035, after)
        self.assertEqual(paused["root"]["mid"], after["root"]["mid"])
        self.root.update(wait=None, waited=10)
        closed = model.live_roots(self.db, active, 1036, paused)["root"]
        self.assertLess(closed["mid"], paused["root"]["mid"])
        self.assertLessEqual(paused["root"]["mid"] - closed["mid"], 4)
        self.assertNotIn("workers", closed)
        self.assertEqual(closed["percent"], int(100*closed["active"]/closed["total_seconds"]))

    def test_cached_fork_does_not_replay_parent_or_claim_parent_reports(self):
        def event(second, tag, key, **kw):
            return dict(timestamp=dt.datetime.fromtimestamp(second, dt.timezone.utc).isoformat(),
                        type="event_msg", payload=dict(type=tag, turn_id=key, **kw))
        meta = dict(type="session_meta", payload=dict(id="agent", subagent_history_start_ordinal=4,
                    source={"subagent": {"thread_spawn": {"parent_thread_id": "root"}}}))
        fork = [meta, dict(type="session_meta", payload=dict(id="root")),
                event(1001, "task_started", "main"), event(1002, "turn_aborted", "main"),
                event(1003, "task_started", "job", turn_attribution={"parent_turn_id": "main"})]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rollout-agent.jsonl"
            path.write_text("".join(json.dumps(x)+"\n" for x in fork), encoding="utf8")
            self.db.execute("INSERT INTO files VALUES(?,?,?)",
                            (str(path), path.stat().st_size, json.dumps(dict(session="root"))))
            model.collect(self.db, path)
            self.assertIsNone(steps.active_turn(self.db, "root"))
            self.assertEqual(steps.active_turn(self.db, "agent")["id"], "job")
            self.assertIsNone(self.db.execute("SELECT outcome FROM turns WHERE id='main'").fetchone())
            with path.open("a", encoding="utf8") as f:
                f.write(json.dumps(event(1043, "task_complete", "job")) + "\n")
            model.collect(self.db, path)
            self.assertEqual(self.db.execute("SELECT session,seconds FROM turns").fetchall(), [("agent", 40)])
            self.assertEqual(self.db.execute("SELECT count(*) FROM training_turns").fetchone()[0], 0)
            self.assertIsNone(steps.active_turn(self.db, "agent"))

    def test_authoritative_completion_repairs_only_embedded_abort(self):
        copy = self.turn("root", "main", 1100)
        model.finish(self.db, copy, 1100.1, "aborted", None)
        model.finish(self.db, self.root, 1300, "completed", None)
        self.assertEqual(self.db.execute("SELECT seconds FROM training_turns").fetchall(), [(300,)])
        # An abort from the original clock is a genuine stop and stays excluded.
        stopped = self.turn("root", "stopped", 1400)
        model.finish(self.db, stopped, 1400.1, "aborted", None)
        model.finish(self.db, stopped, 1500, "completed", None)
        self.assertEqual(self.db.execute("SELECT outcome FROM turns WHERE id='stopped'").fetchone()[0],
                         "aborted")

    def test_worker_heartbeat_keeps_only_its_actual_parent_live(self):
        worker = self.turn("agent", "job", 2250, self.root)
        other = self.turn("other", "separate", 1000)
        self.assertEqual(set(model.live_roots(self.db, [other, worker, self.root], 2300, {})), {"root"})
        self.assertEqual(model.live_roots(self.db, [other, worker, self.root], 4000, {}), {})
