import sqlite3
import unittest

import task_progress as steps
import timing_model as model
import pet_progress


class TaskProgress(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(model.SCHEMA)
        self.turn = self.new_turn("current", 1000)

    def new_turn(self, key, start):
        self.db.execute("INSERT INTO turn_types VALUES(?, 'composer')", (key,))
        return dict(id=key, session="chat", project="app", start=start, waited=0, wait=None,
                    trigger="composer", marks={"start": 0}, phase="start", model="m", effort="high")

    def test_elapsed_progress_retry_wait_replan_and_close(self):
        plan = [("edit", 3), ("test", 1), ("finish", 1)]
        steps.set_steps(self.db, "current", 0, 0, plan, "code", 100)
        self.assertEqual(model.predict_live(self.db, self.turn, 1005)["mid"], 95)
        steps.set_steps(self.db, "current", 60, 1, None)
        steps.set_steps(self.db, "current", 65, 1, None)
        entry = model.predict_live(self.db, self.turn, 1065)
        self.assertEqual((entry["percent"], entry["mid"], entry["total_seconds"]), (65, 35, 100))
        self.assertEqual(entry["report"], "plan")
        self.turn["wait"] = 1065
        waiting = model.predict_live(self.db, self.turn, 1111)
        self.assertTrue(waiting["wait"])
        self.assertEqual((waiting["percent"], waiting["mid"]), (65, 35))
        self.turn.update(wait=None, waited=50)
        self.assertEqual(model.predict_live(self.db, self.turn, 1115)["mid"], 35)
        steps.set_steps(self.db, "current", 70, 1, [("rework", 2), ("test", 1), ("finish", 1)])
        revised = model.predict_live(self.db, self.turn, 1121)
        self.assertEqual((revised["done"], revised["total"], revised["phase"]), (1, 4, "step:1:rework"))
        with self.assertRaises(ValueError):
            steps.set_steps(self.db, "current", 72, 0, None)
        steps.set_steps(self.db, "current", 95, 3, None)
        final = model.predict_live(self.db, self.turn, 1146)
        self.assertEqual(final["label"], "正在收尾")
        self.assertGreater(final["mid"], 0)
        model.finish(self.db, self.turn, 1160, "completed", None)
        history = list(self.db.execute("SELECT began,finished FROM step_runs ORDER BY position"))
        self.assertEqual(history, [(0,60), (None,95), (None,95), (95,110)])
        self.assertEqual(self.db.execute("SELECT category,model,effort,rework FROM task_profiles").fetchone(),
                         ("code","m","high",1))
        self.assertEqual(self.db.execute("SELECT count(*) FROM errors").fetchone()[0], 4)
        later = self.new_turn("next", 1200)
        self.assertNotIn("done", model.predict_live(self.db, later, 1201))

    def test_automatic_reports_survive_short_turn_and_replay(self):
        for _ in range(2):
            state = dict(session="chat", project="app")
            def send(second, kind, tag, **args):
                model.event(self.db, state, dict(type=kind, timestamp=f"1970-01-01T00:00:0{second}Z",
                                               payload=dict(type=tag, **args)))
            send(1, "event_msg", "task_started", turn_id="quick")
            send(2, "response_item", "custom_tool_call", name="exec", input="Get-Content file")
            send(2, "event_msg", "exec_approval_request", call_id="request")
            self.assertTrue(model.predict_live(self.db,state["turn"],2)["wait"])
            send(3, "event_msg", "exec_approval_response")
            send(3, "response_item", "custom_tool_call_output")
            entry = model.predict_live(self.db,state["turn"],3)
            self.assertEqual((entry["report"],entry["phase"],entry["returned"]), ("auto","inspect",1))
            self.assertNotIn("done",entry)
            send(4, "event_msg", "task_complete", turn_id="quick")
        rows = self.db.execute("SELECT state FROM turn_updates WHERE turn='quick' ORDER BY rowid")
        self.assertEqual([r[0] for r in rows], ["start","inspect","waiting","resumed","result","completed"])

    def test_stage_prior_skips_future_aborted_and_paused_turns(self):
        for i, duration in enumerate([10, 20, 30, 500, 500, 500]):
            key = str(i)
            turn = self.new_turn(key, 0 if i < 5 else 900)
            turn["paused"] = i == 4
            steps.set_steps(self.db, key, 0, 0, [("test", 1)], "debug", 50)
            model.finish(self.db, turn, turn["start"]+duration, "aborted" if i == 3 else "completed", None)
        steps.set_steps(self.db, "current", 0, 0, [("test", 2)], "debug", 100)
        prediction = model.predict_live(self.db, self.turn, 1005)
        self.assertEqual((prediction["mid"], prediction["samples"]), (35, 3))
        overdue = model.predict_live(self.db, self.turn, 1060)
        self.assertGreater(overdue["mid"], 0)
        self.assertEqual(overdue["total_seconds"], 60 + overdue["mid"])

    def test_whole_turn_clock_during_a_long_first_step(self):
        steps.set_steps(self.db, "current", 0, 0, [("edit",2),("build",3),("test",1)], "code", 120)
        early = model.predict_live(self.db, self.turn, 1012)
        later = model.predict_live(self.db, self.turn, 1024)
        self.assertEqual((early["mid"], early["percent"]), (108, 10))
        self.assertEqual((later["mid"], later["percent"]), (96, 20))
        for age in (40, 120, 300):
            entry = model.predict_live(self.db, self.turn, 1000+age)
            self.assertEqual(entry["done"], 0)
            self.assertGreater(entry["mid"], 80)  # 3 build units and 1 test unit still pending
            self.assertEqual(entry["percent"], int(100*age/(age+entry["mid"])))
        steps.set_steps(self.db, "current", 310, 0, [("edit",2),("build",3),("test",1),("finish",1)])
        expanded = model.predict_live(self.db, self.turn, 1300)
        self.assertAlmostEqual(expanded["mid"]-entry["mid"], 20)

    def test_cold_start_and_all_steps_reported_still_have_time(self):
        self.assertGreater(model.predict_live(self.db,self.turn,1001)["mid"],0)
        steps.set_steps(self.db, "current", 2, 0, [("test",1)], "review")
        self.assertGreater(model.predict_live(self.db,self.turn,1005)["mid"],0)
        steps.set_steps(self.db, "current", 10, 1, None)
        final = model.predict_live(self.db,self.turn,1050)
        self.assertEqual((final["done"], final["total"]), (1, 1))
        self.assertLess(final["percent"], 100)
        self.assertGreater(final["mid"], 0)

    def test_external_report_keeps_later_steps_after_overrun(self):
        job = dict(start=1000, at=1020, done=1, total=4)
        self.assertEqual(pet_progress.estimate_remaining(None,job,1030),50)
        self.assertGreater(pet_progress.estimate_remaining(None,job,1100),40)

    def add_history(self, key, project, category, timings, start=0, waited=0, outcome="completed"):
        turn = self.new_turn(key, start)
        turn.update(project=project, waited=waited)
        plan = [(name, units) for name, units, _ in timings]
        steps.set_steps(self.db, key, 0, 0, plan, category)
        active = 0
        for pos, (_, _, duration) in enumerate(timings, 1):
            active += duration
            if pos < len(plan):
                steps.set_steps(self.db, key, active, pos, None)
        model.finish(self.db, turn, start + active + waited, outcome, None)

    def test_audio_learns_legacy_work_by_plan_size_and_excludes_invalid_history(self):
        project = "F:/CubaseProgram/recording"
        self.assertIn("audio", steps.CATEGORIES)
        self.assertTrue(steps.is_audio_plan("content", project))
        self.assertTrue(steps.is_audio_plan("research", project.replace("/", "\\")))
        self.assertFalse(steps.is_audio_plan("debug", project))
        self.assertFalse(steps.is_audio_plan("content", "tools/cubaseprogram-tests"))
        # Only one earlier audio plan, with two separate listening passes.
        long = [("test", 3, 120), ("test", 3, 240), ("finish", 1, 20)]
        self.add_history("old", project, "content", long)
        self.add_history("future", project, "audio", long, start=900)
        self.add_history("aborted", project, "audio", long, outcome="aborted")
        self.add_history("wait", project, "audio", long, waited=50)
        self.add_history("batch", project, "audio", long)
        self.db.execute("UPDATE step_runs SET began=NULL WHERE turn='batch' AND position=0")
        for i in range(4):
            self.add_history(str(i), "studio", "content", [("test", 1, 5), ("finish", 1, 5)])
        rate, history, count = steps.audio_history(self.db, self.turn, 1000, 6)
        self.assertEqual((rate, history["test"], count), (40, [60], 1))
        steps.set_steps(self.db, "current", 0, 0, [("test", 3), ("test", 3), ("finish", 1)], "audio")
        prediction = model.predict_live(self.db, self.turn, 1010)
        self.assertEqual((prediction["mid"], prediction["total_seconds"]), (250, 260))

    def test_single_slow_audio_render_does_not_set_its_own_baseline(self):
        self.add_history("slow", "studio", "audio", [("build", 3, 27000), ("finish", 1, 20)],
                         start=-30000)
        self.add_history("normal", "app", "content", [("build", 3, 90), ("finish", 1, 20)])
        steps.set_steps(self.db, "current", 0, 0, [("build", 3), ("finish", 1)], "audio", 120)
        predicted = model.predict_live(self.db, self.turn, 1000)["mid"]
        self.assertGreater(predicted, 110)
        self.assertLess(predicted, 200)

    def test_initial_workload_survives_replan_and_calibration_respects_cutoff(self):
        plan = [("inspect", 4), ("edit", 4), ("test", 3), ("finish", 1)]
        steps.set_steps(self.db, "current", 0, 0, plan, "code", 600)
        history = [("build", 4, 400), ("build", 4, 400), ("build", 4, 400)]
        def add(key, **kwargs):
            self.add_history(key, "app", "code", history, **kwargs)

        for i in range(7):
            add(str(i), start=-2000)
        add("wait", start=-2000, waited=10)
        add("failed", start=-2000, outcome="aborted")
        add("parallel", start=-190)  # Ends after current starts but before the next poll.
        add("future", start=400)
        self.assertEqual(model.predict_live(self.db, self.turn, 1020)["mid"], 580)
        add("eighth", start=-2000)
        prediction = model.predict_live(self.db, self.turn, 1020)
        self.assertGreater(prediction["mid"], 580)
        self.assertLess(prediction["mid"], 2 * 580)
        self.assertEqual(prediction["total_seconds"], 20 + prediction["mid"])
        self.assertEqual(prediction["percent"], int(2000 / prediction["total_seconds"]))
        steps.set_steps(self.db, "current", 30, 1, [("edit", 4), ("rework", 4),
                                                   ("test", 3), ("finish", 1)])
        units = self.db.execute("SELECT units FROM plan_workloads WHERE turn='current'").fetchone()
        self.assertEqual(units, (12,))
        revised = model.predict_live(self.db, self.turn, 1030)
        self.assertEqual((revised["done"], revised["total"]), (1, 5))
        self.turn["wait"] = 1030
        self.assertEqual(model.predict_live(self.db, self.turn, 1200)["mid"], revised["mid"])

    def test_calibration_tapers_and_skips_finish_small_plans_and_unknown_origins(self):
        for i in range(10):
            self.add_history(str(i), "app", "audio", [("build", 4, 400)] * 3, start=-2000)
        def calibrated(stage="build", age=0, left=600, category="code"):
            return steps.calibrate_plan(self.db, self.turn, category, stage, age, 1000 + age, left)
        self.assertEqual(calibrated(), 600)
        steps.set_steps(self.db, "current", 0, 0, [("edit", 4)] * 3, "code", 600)
        self.assertEqual(calibrated("finish"), 600)
        self.assertEqual(calibrated(left=240), 240)
        self.assertGreater(calibrated(age=300), 600)
        self.assertLess(calibrated(age=300), calibrated())
        self.assertLess(calibrated(age=300, category="audio"), calibrated(age=300))
        self.assertGreater(calibrated(age=1500, left=15), 0)
        self.turn = self.new_turn("tiny", 1000)
        steps.set_steps(self.db, "tiny", 0, 0, [("test", 4), ("edit", 4)], "debug", 600)
        self.assertEqual(calibrated(), 600)

    def test_audio_adjusts_future_work_during_overrun_but_not_finish(self):
        self.turn["project"] = "f:/cubaseprogram/song"
        plan = [("build", 3), ("test", 2), ("finish", 1)]
        steps.set_steps(self.db, "current", 0, 0, plan, "content", 180)
        late = model.predict_live(self.db, self.turn, 1270)
        reserve = steps.remaining_in_step(90, 270, 3, [])
        self.assertGreater(late["mid"], reserve + 60 + 30)
        self.assertEqual(late["percent"], int(27000 / (270 + late["mid"])))
        steps.set_steps(self.db, "current", 270, 1, None)
        steps.set_steps(self.db, "current", 410, 2, None)
        final = model.predict_live(self.db, self.turn, 1415)
        self.assertEqual((final["phase"], final["mid"]), ("step:2:finish", 25))
        self.assertGreater(model.predict_live(self.db, self.turn, 1600)["mid"], 0)

    def test_real_events_and_same_category_without_skill(self):
        state = {"turn": self.turn}
        def emit(kind, **payload):
            model.event(self.db, state, dict(type=kind, timestamp="1970-01-01T00:16:45Z", payload=payload))
        emit("turn_context", turn_id="current", model="m2", effort="medium")
        emit("response_item", type="message", role="user", content=[{"text":"排查报错"}])
        emit("response_item", type="custom_tool_call", name="exec", input="python -m unittest")
        emit("response_item", type="custom_tool_call", name="exec", input="tools.apply_patch(...)")
        model.finish(self.db, self.turn, 1100, "completed", None)
        profile = self.db.execute("SELECT * FROM task_profiles").fetchone()
        self.assertEqual(profile, ("current", "debug", "m2", "medium", 2, 1))
        for i in range(12):
            t = self.new_turn(str(i), 100)
            t["category"] = "code" if i < 5 else "review"
            model.finish(self.db, t, 120 if i < 5 else 200, "completed", None)
        later = self.new_turn("next", 1300)
        baseline = model.forecast(self.db, later, 1300)[1]
        later["category"] = "code"
        self.assertLess(model.forecast(self.db, later, 1300)[1], baseline)
