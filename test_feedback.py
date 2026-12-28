import sqlite3
import unittest
import feedback
import timing_model


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(timing_model.SCHEMA)

    def turn(self, n, estimate, eligible=1, category="code"):
        key=f"private-{n}"
        start=n*100
        self.db.execute("INSERT INTO turns VALUES(?,?,?,?,?,?,?,?)",
                        (key,"private","private",start,start+90,90,10,"completed"))
        self.db.execute("INSERT INTO sample_quality VALUES(?,?,?)",(key,eligible,"test"))
        self.db.execute("INSERT INTO task_profiles VALUES(?,?,?,?,?,?)",
                        (key,category,"private","private",1,0))
        for age,remaining in [(10,estimate),(60,20)]:
            self.db.execute("INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?)",
                            (key,start+age,"start",age,1,remaining,200,1))

    def test_first_only_and_wait_deduction(self):
        self.turn(1,40)
        self.turn(2,120)
        self.turn(3,5,0)
        text=feedback.summarize(self.db)
        self.assertIn("误差中位数 40.0 秒",text)
        self.assertIn("±30 秒命中 50%",text)
        self.assertIn("低估 50%",text)
        self.assertIn("实际剩余 70.0 秒",text)

    def test_only_allowed_labels(self):
        self.turn(1,60,category="private")
        text=feedback.summarize(self.db)
        self.assertNotIn("private",text)
        self.assertIn("其他",text)

    def test_empty_and_limit(self):
        self.assertEqual(feedback.summarize(self.db),"")
        self.turn(0,500,category="audio")
        for i in range(1,101):
            self.turn(i,60)
        text=feedback.summarize(self.db)
        self.assertIn("100 轮", text)
        self.assertNotIn("音频", text)
