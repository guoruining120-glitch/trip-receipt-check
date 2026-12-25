import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from scripts.check import FIELDS, compare, instant, load, report


AS_OF = instant("2035-04-10T10:00+08:00")
PLAN = "A,计划,2035-04-09T09:00+08:00,2035-04-12T12:00+08:00,甲,乙,2,,,"
ORDER = "A,订单,2035-04-10T01:55+00:00,2035-04-12T04:00+00:00,甲,乙,2,是,是,否"


def records(*rows):
    stream = io.StringIO("\n".join([",".join(FIELDS), *rows]))
    return load(stream)["A"]


class TestCheck(unittest.TestCase):
    def test_demo(self):
        path = Path(__file__).resolve().parents[1] / "examples" / "demo.csv"
        with path.open(encoding="utf-8-sig", newline="") as stream:
            groups = load(stream)
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(report(groups, AS_OF, 24), 1)
        self.assertIn("已出票＝未知", output.getvalue())
        self.assertIn("冲突 · 人数", output.getvalue())
        self.assertNotIn("冲突 · 出发时间", output.getvalue())

    def test_same_instant_and_optional_receipt(self):
        rows = records(PLAN, ORDER)
        self.assertEqual(compare(rows, AS_OF, 24)[1], [])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(report({"A": rows}, AS_OF, 24), 0)

    def test_no_inheritance_and_ignore_future(self):
        partial = ORDER.replace("01:55", "01:56").replace(",是,是,", ",是,,")
        future = ORDER.replace("01:55", "02:01")
        active, notes = compare(records(PLAN, partial, future, ORDER), AS_OF, 24)
        self.assertEqual(active["订单"]["已出票"], "")
        self.assertTrue(any("缺证" in n and "已出票" in n for n in notes))

    def test_tied_times_across_offsets(self):
        other = ORDER.replace("01:55+00:00", "09:55+08:00")
        active, notes = compare(records(PLAN, ORDER, other), AS_OF, 24)
        self.assertNotIn("订单", active)
        self.assertTrue(notes)

    def test_old_or_missing_order(self):
        old = ORDER.replace("04-10", "04-09")
        receipt = ORDER.replace("订单", "回执")
        for rows in ((PLAN, old), (PLAN, receipt), (ORDER,), (PLAN,)):
            with self.subTest(rows=rows):
                self.assertTrue(compare(records(*rows), AS_OF, 24)[1])

    def test_negative_and_cancelled(self):
        for states in ("否,是,否", "是,否,否", "是,是,是"):
            changed = ORDER.replace("是,是,否", states)
            with self.subTest(states=states):
                self.assertTrue(compare(records(PLAN, changed), AS_OF, 24)[1])

    def test_payment_conflict_is_preserved(self):
        receipt = ORDER.replace("订单", "回执").replace("是,是,否", "否,是,否")
        _, notes = compare(records(PLAN, ORDER, receipt), AS_OF, 24)
        self.assertTrue(any("冲突" in n and "已付款" in n for n in notes))

    def test_incomplete_or_invalid(self):
        for row in ("", ORDER[:-2], ORDER.replace("+00:00", ""),
                    ORDER.replace("+00:00", "+08:63"), ORDER.replace("2,是", "0,是"),
                    ORDER.replace("订单", "计划"), ORDER.replace("是", "可能")):
            with self.subTest(row=row), self.assertRaises(ValueError):
                records(row)


if __name__ == "__main__":
    unittest.main()
