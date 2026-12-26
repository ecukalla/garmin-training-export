"""send_blood_pressure against a fake Garmin that keeps what it is sent."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

import garmin_export as ge
import send_blood_pressure as sbp
from tests.stubs import StubGarmin

NOW = datetime.now().replace(microsecond=0)
HEAD = "date,time,systolic,diastolic,pulse,movement\n"


def line(ago, *values):
    return f"{NOW - ago:%Y-%m-%d,%H:%M:%S},{','.join(map(str, values))},no\n"


class FakeGarmin(StubGarmin):
    def __init__(self, *kept, fail_at=None, saves_failed=False):
        super().__init__()
        self.kept, self.posts = [self.entry(NOW - ago, *v) for ago, *v in kept], []
        self.fail_at, self.saves_failed, self.reads_left = fail_at, saves_failed, 99

    @staticmethod
    def entry(when, systolic, diastolic):
        return {"measurementTimestampLocal": when.strftime("%Y-%m-%dT%H:%M:%S.0"),
                "systolic": systolic, "diastolic": diastolic}

    def get_blood_pressure(self, start, end):
        self.reads_left -= 1
        if self.reads_left < 0:
            raise ConnectionError("offline")
        return {"measurementSummaries": [{"measurements": [
            m for m in self.kept if start <= m["measurementTimestampLocal"][:10] <= end]}]}

    def set_blood_pressure(self, systolic, diastolic, pulse, timestamp, notes):
        self.posts.append((systolic, diastolic, pulse, timestamp, notes))
        failed = len(self.posts) == self.fail_at
        if not failed or self.saves_failed:
            self.kept.append(self.entry(datetime.fromisoformat(timestamp), systolic, diastolic))
        if failed:
            raise ConnectionError("dropped")


class SendTest(unittest.TestCase):
    def run_script(self, garmin, text, *options):
        """(exit code, JSON answer or printed text) of one run."""
        with tempfile.TemporaryDirectory() as folder:
            p = os.path.join(folder, "readings.csv")
            with open(p, "w") as f:
                f.write(text)
            out = io.StringIO()
            with mock.patch.object(ge, "login", lambda: garmin), contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(io.StringIO()):
                try:
                    sbp.main([p, *options])
                    code = 0
                except SystemExit as e:
                    code = e.code
        return code, json.loads(out.getvalue()) if "--json" in options and out.getvalue() else out.getvalue()

    def statuses(self, garmin, text, *options):
        code, answer = self.run_script(garmin, text, "--json", *options)
        return code, [r["status"] for r in answer]

    two = HEAD + line(timedelta(hours=1), 121, 81, 61) + line(timedelta(days=2), 122, 82, 62)

    def test_preview_sends_nothing(self):
        g = FakeGarmin()
        self.assertEqual(self.statuses(g, self.two), (0, ["new", "new"]))
        self.assertEqual(g.posts, [])

    def test_send_adds_with_time_zone_and_note_then_never_again(self):
        g = FakeGarmin()
        self.assertEqual(self.statuses(g, self.two, "--send"), (0, ["sent", "sent"]))
        self.assertEqual(g.posts[0], (122, 82, 62, (NOW - timedelta(days=2)).astimezone().isoformat(), "Omron"))
        self.assertEqual(self.statuses(g, self.two, "--send"), (0, ["in Garmin", "in Garmin"]))
        self.assertEqual(len(g.posts), 2)

    def test_reading_typed_by_hand_is_recognised(self):
        g = FakeGarmin((timedelta(hours=1, minutes=-40), 121, 81))
        self.assertEqual(self.statuses(g, self.two), (0, ["new", "in Garmin"]))

    def test_same_values_much_later_are_another_reading(self):
        g = FakeGarmin((timedelta(hours=5), 121, 81))
        self.assertEqual(self.statuses(g, self.two), (0, ["new", "new"]))

    def test_one_in_garmin_covers_one_of_two_alike(self):
        twice = HEAD + line(timedelta(minutes=20), 121, 81, 61) + line(timedelta(minutes=10), 121, 81, 66)
        g = FakeGarmin((timedelta(minutes=20), 121, 81))
        self.assertEqual(self.statuses(g, twice, "--send"), (0, ["in Garmin", "sent"]))

    def test_stops_at_an_error_and_reports_what_arrived(self):
        self.assertEqual(self.statuses(FakeGarmin(fail_at=1), self.two, "--send"), (1, ["not sent", "not sent"]))
        lost_answer = FakeGarmin(fail_at=1, saves_failed=True)
        self.assertEqual(self.statuses(lost_answer, self.two, "--send"), (1, ["sent", "not sent"]))
        self.assertEqual(len(lost_answer.posts), 1)

    def test_says_unknown_when_it_cannot_check(self):
        g = FakeGarmin()
        g.reads_left = 2
        self.assertEqual(self.statuses(g, self.two, "--send"), (1, ["unknown", "unknown"]))

    def test_outside_garmins_limits_is_listed_but_not_sent(self):
        g = FakeGarmin()
        code, statuses = self.statuses(g, HEAD + line(timedelta(hours=1), 121, 81, 19), "--send")
        self.assertEqual((code, statuses, g.posts), (0, ["pulse is outside Garmin's 20-250"], []))

    def test_wrong_files_send_nothing(self):
        for bad in (line(timedelta(days=-1), 121, 81, 61), line(timedelta(days=91), 121, 81, 61),
                    line(timedelta(hours=1), 81, 121, 61), line(timedelta(hours=1), "x", 81, 61), ",,121,81,61,no\n", ""):
            with self.subTest(bad):
                g = FakeGarmin()
                code, _ = self.run_script(g, HEAD + bad, "--send")
                self.assertIn("Nothing sent", code)
                self.assertEqual(g.posts, [])

    def test_arguments(self):
        for argv in ([], ["a.csv", "b.csv"], ["a.csv", "--sned"]):
            with self.subTest(argv), self.assertRaises(SystemExit) as stop:
                sbp.main(argv)
            self.assertIn("--send", stop.exception.code)

    def test_plain_output(self):
        _, text = self.run_script(FakeGarmin(), HEAD + line(timedelta(hours=1), 121, 81, 61))
        self.assertIn("121/81  pulse 61  new", text)


if __name__ == "__main__":
    unittest.main()
