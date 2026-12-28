"""Read-only local summary. Only fixed labels and numeric metrics leave this module."""
from contextlib import closing
from pathlib import Path
import sqlite3
from statistics import median

CATEGORIES = dict(code="编程", debug="调试", review="检查", research="调研",
                  content="创作", audio="音频", other="其他")
QUERY = """
WITH firsts AS (
  SELECT e.turn, t.ended, e.estimate, e.actual_remaining, e.absolute_error,
         row_number() OVER (PARTITION BY e.turn ORDER BY e.at) AS seq
  FROM errors e JOIN training_turns t ON t.id=e.turn
  WHERE e.at BETWEEN t.started AND t.ended
)
SELECT p.category, f.estimate, f.actual_remaining, f.absolute_error
FROM firsts f LEFT JOIN task_profiles p ON p.turn=f.turn
WHERE f.seq=1 AND f.actual_remaining>=0 AND f.estimate>=0
ORDER BY f.ended DESC LIMIT 100
"""


def summarize(db):
    rows = list(db.execute(QUERY))
    if not rows:
        return ""
    def line(label, items):
        hits = sum(err <= 30 for _, _, _, err in items)
        error = median(err for _, _, _, err in items)
        low = sum(est < actual for _, est, actual, _ in items)
        return (f"{label}  {len(items)} 轮  ·  误差中位数 {error:.1f} 秒"
                f"  ·  ±30 秒命中 {hits/len(items):.0%}  ·  低估 {low/len(items):.0%}")

    lines = [line("全部", rows)]
    groups = {}
    for row in rows:
        groups.setdefault(CATEGORIES.get(row[0], "其他"), []).append(row)
    for name, items in groups.items():
        lines.append(line(name, items))
    cat, est, actual, _ = rows[0]
    lines.append(f"最近一轮（{CATEGORIES.get(cat, '其他')}）首次预测剩余 {est:.1f} 秒，实际剩余 {actual:.1f} 秒")
    return "\n".join(lines)


def main():
    path = Path(__file__).resolve().parent / "timing" / "turns.sqlite3"
    if path.exists():
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
            print(summarize(db))


if __name__ == "__main__":
    main()
