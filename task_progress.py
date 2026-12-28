"""Per-turn milestones reported by the local Codex skill."""
import argparse
import json
import math
import os
import sqlite3
import statistics
import time
from pathlib import Path


SCHEMA = """
CREATE TABLE IF NOT EXISTS task_profiles(
 turn TEXT PRIMARY KEY, category TEXT, model TEXT, effort TEXT, tools INTEGER, rework INTEGER);
CREATE TABLE IF NOT EXISTS step_plans(
 turn TEXT PRIMARY KEY, category TEXT, initial_rate REAL);
CREATE TABLE IF NOT EXISTS plan_workloads(
 turn TEXT PRIMARY KEY, units INTEGER NOT NULL CHECK(units>0));
CREATE TABLE IF NOT EXISTS step_runs(
 turn TEXT, position INTEGER, stage TEXT, units INTEGER, began REAL, finished REAL,
 PRIMARY KEY(turn,position));
"""

CATEGORIES = ("code", "debug", "review", "research", "content", "audio", "other")
LABELS = {"inspect": "检查项目", "research": "查找资料", "design": "设计方案",
          "edit": "修改代码", "create": "制作内容", "build": "构建项目",
          "test": "验证结果", "rework": "返工修复", "finish": "整理结果"}


def parse_step(value):
    stage, _, units = value.partition(":")
    if stage not in LABELS or units not in ("1", "2", "3", "4"):
        raise argparse.ArgumentTypeError("步骤格式为 阶段:权重，权重为 1 到 4")
    return stage, int(units)


def set_steps(db, turn, age, done, remaining, category=None, initial=None):
    """Record boundaries in active seconds. Completed steps survive a replan."""
    rows = db.execute("""SELECT stage,units,began,finished FROM step_runs
                         WHERE turn=? ORDER BY position""", (turn,)).fetchall()
    completed = sum(row[3] is not None for row in rows)
    if category:
        if rows:
            if [(r[0], r[1]) for r in rows] == remaining:
                return
            raise ValueError("本轮已有计划，请用 step 和 --remaining 更新余下步骤")
        units = sum(weight for _, weight in remaining)
        db.execute("INSERT INTO step_plans VALUES(?,?,?)",
                   (turn, category, initial / units if initial else None))
        # Keep the original workload, even if a later report adds a retry.
        db.execute("INSERT INTO plan_workloads VALUES(?,?)", (turn, units))
    elif not rows:
        raise ValueError("本轮尚未创建计划")
    if not completed <= done <= len(rows):
        raise ValueError("已完成数超出本轮范围")
    if done > completed:
        # A batched update measures one block. Do not train on invented split times.
        db.execute("UPDATE step_runs SET finished=? WHERE turn=? AND position<? AND finished IS NULL",
                   (age, turn, done))
        if done - completed > 1:
            db.execute("UPDATE step_runs SET began=NULL WHERE turn=? AND position=?", (turn, completed))
    if remaining and [(r[0], r[1]) for r in rows[done:]] != remaining:
        # Preserve time spent on the current step if only later steps changed.
        keep = int(done < len(rows) and rows[done][0] == remaining[0][0])
        if keep:
            db.execute("UPDATE step_runs SET units=? WHERE turn=? AND position=?",
                       (remaining[0][1], turn, done))
        db.execute("DELETE FROM step_runs WHERE turn=? AND position>=?", (turn, done + keep))
        db.executemany("INSERT INTO step_runs VALUES(?,?,?,?,NULL,NULL)",
                       ((turn, i, stage, units) for i, (stage, units) in enumerate(remaining[keep:], done + keep)))
    db.execute("UPDATE step_runs SET began=? WHERE turn=? AND position=? AND began IS NULL",
               (age, turn, done))


def step_rates(db, t, category, now):
    rows = db.execute("""SELECT s.stage,(s.finished-s.began)/s.units, t.project,
                                p.category,p.model,p.effort
                         FROM training_turns t JOIN step_runs s ON s.turn=t.id
                         JOIN task_profiles p ON p.turn=t.id
                         WHERE t.ended<=? AND t.wait_seconds=0 AND s.finished>s.began
                         ORDER BY t.ended DESC LIMIT 512""", (now,))
    rates = {}
    for stage, rate, project, kind, model, effort in rows:
        groups = rates.setdefault(stage, [[], [], [], []])
        groups[0].append(rate)
        if kind == category:
            groups[1].append(rate)
            if project == t["project"]:
                groups[2].append(rate)
                if model == t.get("model") and effort == t.get("effort"):
                    groups[3].append(rate)
    return {stage: next((group[:32] for group in reversed(groups) if len(group) >= 3), groups[0])
            for stage, groups in rates.items()}


def is_audio_plan(category, project):
    # Recognize existing Cubase plans without relabelling their stored history.
    if category == "audio":
        return True
    folders = (project or "").casefold().replace("\\", "/").split("/")
    return category in ("research", "content", "other") and any(
        folder in ("cubaseprogram", "cubase", "cubase projects") for folder in folders)


def audio_history(db, t, now, size):
    """Compare complete plans by work units. A repeated test is not another task."""
    rows = db.execute("""
        SELECT p.id,p.project,p.category,s.stage,s.units,s.finished-s.began FROM (
            SELECT t.id,t.project,t.ended,k.category FROM training_turns t
            JOIN step_plans k ON k.turn=t.id
            WHERE t.ended<=? AND t.wait_seconds=0 AND t.id<>?
            ORDER BY t.ended DESC LIMIT 256
        ) p JOIN step_runs s ON s.turn=p.id ORDER BY p.ended DESC,s.position
        """, (now, t["id"]))
    plans = {}
    for key, project, category, stage, units, duration in rows:
        plans.setdefault((key, project, category), []).append((stage, units, duration))

    audio, other = [], []
    for (_, project, category), steps in plans.items():
        if any(not duration or duration < 0 for _, _, duration in steps):
            continue  # Includes batched reports without individual timings.
        work = [(units, duration) for stage, units, duration in steps if stage != "finish"]
        total = sum(units for units, _ in work)
        if not total or max(size, total) > 1.5 * min(size, total):
            continue
        rate = sum(duration for _, duration in work) / total
        group = audio if is_audio_plan(category, project) else other
        group.append((abs(total - size), rate, steps))

    for group in (audio, other):
        group.sort(key=lambda item: item[0])
    peers = (audio + other)[:12]
    if not peers:
        return None
    # Keep the fallback independent: a lone audio outlier must not move its own baseline.
    pace = statistics.median(rate for _, rate, _ in other[:12]) if other else 30
    if audio:
        matches = audio[:12]
        local = statistics.median(rate for _, rate, _ in matches)
        if len(matches) < 3:
            local = min(2 * pace, max(pace / 2, local))
        pace = (2 * pace + len(matches) * local) / (len(matches) + 2)
    rates = {}
    for _, _, steps in peers:
        # Repeated listening passes inform one rate per task for each stage.
        totals = {}
        for stage, units, duration in steps:
            weight, seconds = totals.get(stage, (0, 0))
            totals[stage] = weight + units, seconds + duration
        for stage, (weight, seconds) in totals.items():
            rates.setdefault(stage, []).append(seconds / weight)
    return pace, rates, len(peers)


def remaining_in_step(budget, spent, units, history):
    """Allow for unfinished work before the original countdown reaches zero."""
    left = budget - spent
    if left >= budget / 3:
        return left
    longer = [rate * units - spent for rate in history if rate * units > spent]
    # Sparse history: extend cautiously as this step runs longer than expected.
    reserve = math.sqrt(budget * max(budget, spent)) / 3
    if len(longer) >= 3:
        reserve = statistics.median(longer)
    blend = min(1, (spent / budget - 2 / 3) * 3)
    return max(1, left * (1 - blend) + reserve * blend)


def time_percent(age, remaining):
    return min(99, int(100 * age / (age + remaining)))


def calibrate_plan(db, t, category, stage, age, now, remaining):
    """Anchor early estimates to actual whole-turn times for similar initial plans."""
    total = age + remaining
    if stage == "finish" or total <= 300 or "parent_session" in t:
        return remaining
    origin = db.execute("SELECT units FROM plan_workloads WHERE turn=?", (t["id"],)).fetchone()
    if not origin or origin[0] <= 8:
        return remaining
    units = origin[0]
    audio = is_audio_plan(category, t["project"])
    kind = "audio" if audio else category
    # Fix the historical cutoff at turn start. Parallel tasks finishing during
    # this turn must not change the baseline halfway through a countdown.
    rows = db.execute("""
        SELECT t.seconds,w.units,t.project,p.category,p.effort,p.model
        FROM training_turns t JOIN plan_workloads w ON w.turn=t.id
        JOIN task_profiles p ON p.turn=t.id
        WHERE t.ended<=? AND t.id<>? AND t.wait_seconds=0 AND t.seconds>0
        ORDER BY t.ended DESC LIMIT 192""", (min(now, t.get("start", now)), t["id"]))
    neighbors = []
    for seconds, size, project, past_kind, effort, model in rows:
        if max(units, size) > 2 * min(units, size):
            continue
        if is_audio_plan(past_kind, project):
            past_kind = "audio"
        distance = (abs(math.log(units / size)) + .35 * (effort != t.get("effort"))
                    + .25 * (past_kind != kind) + .1 * (project != t["project"])
                    + .2 * (model != t.get("model")))
        neighbors.append((distance, seconds / size))
    if len(neighbors) < 8:
        return remaining
    neighbors.sort(key=lambda item: item[0])
    target = units * statistics.median(rate for _, rate in neighbors[:20])

    # Phase in for substantial plans. Taper as real progress takes over,
    # faster for audio, which already has a separate model for stage budgets.
    fraction = remaining / total
    trust = min(1, (units - 8) / 4) * min(1, (total - 300) / 240)
    trust *= fraction ** 2 if audio else min(1, 1.25 * fraction)
    if target > total:
        # Require evidence of a long task before lengthening a short estimate.
        trust *= min(1, max(0, (target - 720) / 300))
    adjustment = max(-.30 * remaining, min(.90 * remaining, target - total))
    # Always keep some responsiveness to live budgets and scope changes.
    return remaining + .85 * trust * adjustment


def planned_forecast(db, t, age, now, entry):
    plan = db.execute("SELECT category,initial_rate FROM step_plans WHERE turn=?", (t["id"],)).fetchone()
    if not plan:
        return None
    rows = db.execute("""SELECT stage,units,began,finished FROM step_runs
                         WHERE turn=? ORDER BY position""", (t["id"],)).fetchall()
    done = sum(end is not None for _, _, _, end in rows)
    entry.update(done=done, total=len(rows))
    pending = rows[done:]
    if not pending:
        # A final report can precede the actual end of the turn.
        pending = [("finish", 1, rows[-1][3], None)]
    stage, _, began, _ = pending[0]
    label = "正在收尾" if stage == "finish" and len(pending) == 1 else LABELS[stage]
    entry.update(label=label, phase=f"step:{done}:{stage}")
    category, initial = plan
    audio = is_audio_plan(category, t["project"])
    size = sum(units for name, units, _, _ in rows if name != "finish")
    peers = audio_history(db, t, now, size) if audio and size else None
    if peers:
        pace, rates, samples = peers
    else:
        rates = step_rates(db, t, category, now)
        samples = sum(len(rates.get(name, [])) for name in {row[0] for row in pending})
    measured = [(end - start, units) for _, units, start, end in rows[:done]
                if start is not None and end > start]
    observed_units = sum(units for _, units in measured)
    seconds = sum(duration for duration, _ in measured)
    budgets = []
    for name, units, _, _ in pending:
        history = rates.get(name, [])
        prior = statistics.median(history) if history else initial
        if audio and name == "finish":
            # Rendering or repeated listening should not stretch the final reply.
            budgets.append(units * (statistics.median(history) if history else 30))
            continue
        if peers:
            prior = (2 * pace + min(prior, 2 * pace)) / 3 if len(history) >= 3 else pace
        if not prior and not observed_units:
            prior = 30
            entry["rough"] = True
        # Trust measured pace progressively, keeping a stronger prior for familiar steps.
        weight = min(8, samples if peers else len(history) or 2) if prior else 0
        rate = ((prior or 0) * weight + seconds) / (weight + observed_units)
        budgets.append(units * rate)

    # Only the current step has started. All later steps still need their full budgets.
    spent = max(0, age - began)
    current = remaining_in_step(budgets[0], spent, pending[0][1], rates.get(stage, []))
    remaining = current + sum(budgets[1:])
    if audio and stage != "finish" and spent > budgets[0]:
        # A slow step provides a lower bound on pace even before its next report.
        later_units = sum(units for name, units, _, _ in pending[1:] if name != "finish")
        excess = spent - budgets[0]
        remaining += later_units * excess / (8 + observed_units + pending[0][1])
    if spent > budgets[0] * 2 / 3:
        entry["rough"] = True
    current_share = current / remaining if stage != "finish" else 0
    remaining = calibrate_plan(db, t, category, stage, age, now, remaining)
    entry["current_seconds"] = current_share * remaining
    entry["percent"] = time_percent(age, remaining)
    return remaining, samples


def active_turn(db, session):
    # The collector may be one poll behind when a new turn starts in the same chat.
    row = db.execute("""SELECT path,offset,json_extract(state,'$.turn') FROM files
                        WHERE json_extract(state,'$.session')=? AND json_extract(state,'$.turn.id') IS NOT NULL
                        ORDER BY json_extract(state,'$.turn.start') DESC LIMIT 1""", (session,)).fetchone()
    if not row or not Path(row[0]).is_file():
        return None
    with open(row[0], "rb") as stream:
        stream.seek(row[1])
        for line in stream:
            if b'"event_msg"' not in line[:120]:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                return None
            if event["payload"].get("type") in ("task_started", "turn_started", "task_complete",
                                                 "turn_complete", "turn_aborted", "task_failed"):
                return None
    return json.loads(row[2])


def main():
    from timing_model import DATA, elapsed, forecast
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    plan = commands.add_parser("plan")
    plan.add_argument("category", choices=CATEGORIES)
    plan.add_argument("remaining", type=parse_step, nargs="+")
    step = commands.add_parser("step")
    step.add_argument("done", type=int)
    step.add_argument("--remaining", type=parse_step, nargs="+")
    args = parser.parse_args()
    session = os.environ.get("CODEX_THREAD_ID")
    path = DATA / "turns.sqlite3"
    if not session or not path.is_file():
        parser.error("需要在运行 CodexPet 的本机 Codex 会话内上报")
    with sqlite3.connect(path, timeout=5) as db:
        db.executescript(SCHEMA)
        for _ in range(15):
            db.execute("BEGIN IMMEDIATE")
            t = active_turn(db, session)
            if t:
                break
            db.rollback()
            time.sleep(.4)
        if not t:
            parser.error("未找到本轮活动记录")
        now = time.time()
        age = elapsed(t, now)
        try:
            if args.command == "plan":
                prior = forecast(db, dict(t, category=args.category), now)
                set_steps(db, t["id"], age, 0, args.remaining, args.category, prior[1] if prior else None)
            else:
                set_steps(db, t["id"], age, args.done, args.remaining)
        except ValueError as err:
            parser.error(str(err))
        entry = {}
        planned_forecast(db, t, age, now, entry)
        print(f"{entry['done']}/{entry['total']} · {entry['label']} · {entry['percent']}%")


if __name__ == "__main__":
    main()
