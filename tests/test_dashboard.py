"""The dashboard page, the paper picks and the morning routine — offline, on made-up data."""
import contextlib
import io
import json
import os
import plistlib
import re
import types
import unittest
import urllib.error
from datetime import date, timedelta
from unittest import mock

import dashboard
import garmin_export as ge
import morning
import papers

DAY = date(2026, 3, 10)


def result(ref, cited=0, types_=("Meta-Analysis",), published="2026-02-08", **extra):
    """One Europe PMC search result."""
    return {"id": ref, "title": f"Paper {ref}.", "citedByCount": cited, "doi": f"10.1/{ref}",
            "firstPublicationDate": published, "pubTypeList": {"pubType": list(types_)},
            "journalInfo": {"journal": {"title": "A Journal"}}, "isOpenAccess": "Y",
            "abstractText": "<h4>Methods</h4>We looked.<h4>Conclusions</h4>It helped.", **extra}


def remove(*files):
    for p in files:
        if os.path.exists(p):
            os.remove(p)


class PaperText(unittest.TestCase):
    def test_plain_strips_markup_even_when_escaped_and_keeps_a_less_than_sign(self):
        self.assertEqual(papers.plain("Muc<sup>T</sup> &lt;i&gt;x&lt;/i&gt;  p < 0.05 &amp; up"),
                         "Muc T x p < 0.05 & up")
        self.assertEqual(papers.plain(None), "")

    def test_conclusion_takes_the_labelled_section(self):
        self.assertEqual(papers.conclusion(
            "<h4>Results</h4>Big.<h4>Conclusions and relevance</h4>It works.<h4>Funding</h4>X"),
            "It works.")

    def test_conclusion_falls_back_to_the_last_two_sentences(self):
        self.assertEqual(papers.conclusion("One. Two. Three."), "Two. Three.")

    def test_a_long_conclusion_is_cut_at_a_word(self):
        text = papers.conclusion("<h4>Conclusion</h4>" + "word " * 200)
        self.assertTrue(text.endswith("word…"))
        self.assertLessEqual(len(text), papers.CONCLUSION_CHARS + 1)


class PaperChoice(unittest.TestCase):
    def test_stronger_evidence_and_faster_citations_score_higher(self):
        meta, trial = result("a"), result("b", types_=["Randomized Controlled Trial"])
        self.assertGreater(papers.score(meta, DAY), papers.score(trial, DAY))
        self.assertGreater(papers.score(result("c", 9), DAY), papers.score(meta, DAY))
        old = result("d", 9, published="2016-02-08")
        self.assertGreater(papers.score(result("c", 9), DAY), papers.score(old, DAY))

    def test_best_skips_papers_already_shown(self):
        found = [result("a", 50), result("b")]
        self.assertEqual(papers.best(found, {"a"}, DAY)["id"], "b")
        self.assertIsNone(papers.best(found, {"a", "b"}, DAY))

    def test_topics_rotate_through_all_of_them(self):
        days = [papers.topics_for(DAY + timedelta(days=i)) for i in range(5)]
        self.assertTrue(all(len(set(d)) == papers.PER_DAY for d in days))
        self.assertEqual({t for d in days for t in d}, set(papers.TOPICS))

    def test_paper_keeps_the_display_fields_and_builds_its_own_link(self):
        p = papers.paper(result("7", 3, doi="10.1/a b\"><x"), "sleep")
        self.assertEqual(p["url"], "https://doi.org/10.1/a%20b%22%3E%3Cx")
        self.assertEqual((p["title"], p["type"], p["conclusion"], p["topic_label"]),
                         ("Paper 7", "Meta-analysis", "It helped.", "Sleep"))
        self.assertEqual(papers.paper(result("7", doi=None), "sleep")["url"],
                         "https://europepmc.org/article/MED/7")


class PaperRefresh(unittest.TestCase):
    def setUp(self):
        remove(papers.PAPERS_JSON)
        self.queries = []

    def search(self, query):
        self.queries.append(query)
        return [result(str(i), cited=20 - i) for i in range(20)]

    def test_one_paper_per_topic_plus_a_landmark_none_repeated(self):
        with mock.patch.object(papers, "search", self.search):
            first = papers.refresh(DAY)["days"][0]["papers"]
            second = papers.refresh(DAY + timedelta(days=1))
        self.assertEqual([p["topic"] for p in first], [*papers.topics_for(DAY),
                                                       papers.topics_for(DAY)[0]])
        self.assertEqual([p["landmark"] for p in first], [False] * papers.PER_DAY + [True])
        self.assertEqual(len(set(second["seen"])), 2 * (papers.PER_DAY + 1))
        self.assertEqual([d["date"] for d in second["days"]], ["2026-03-11", "2026-03-10"])

    def test_the_same_day_is_searched_once(self):
        with mock.patch.object(papers, "search", self.search):
            papers.refresh(DAY)
            n = len(self.queries)
            papers.refresh(DAY)
        self.assertEqual(len(self.queries), n)

    def test_the_queries_are_the_same_whatever_the_readings_say(self):
        with mock.patch.object(papers, "search", self.search):
            papers.refresh(DAY)
            before = list(self.queries)
            remove(papers.PAPERS_JSON)
            self.addCleanup(remove, ge.BP_CSV)
            ge.write_csv(ge.BP_CSV, ge.BP_COLS, [{"date": "2026-03-10", "systolic": "199"}])
            self.queries.clear()
            papers.refresh(DAY)
        self.assertCountEqual(self.queries, before)        # searches run side by side

    def test_a_failed_search_leaves_the_earlier_picks(self):
        with mock.patch.object(papers, "search", self.search):
            papers.refresh(DAY)
        with mock.patch.object(papers, "search", side_effect=urllib.error.URLError("down")), \
                self.assertRaises(OSError):
            papers.refresh(DAY + timedelta(days=1))
        self.assertEqual(len(ge.load_state(papers.PAPERS_JSON, {})["days"]), 1)

    def test_no_match_saves_nothing_so_the_day_is_tried_again(self):
        with mock.patch.object(papers, "search", return_value=[]):
            self.assertEqual(papers.refresh(DAY)["days"], [])
        self.assertFalse(os.path.exists(papers.PAPERS_JSON))

    def test_search_sends_only_the_query_and_reads_the_results(self):
        with mock.patch.object(papers.urllib.request, "urlopen") as opened:
            opened.return_value.__enter__.return_value = io.StringIO(
                json.dumps({"resultList": {"result": [{"id": "1"}]}}))
            self.assertEqual(papers.search("sleep"), [{"id": "1"}])
        req = opened.call_args.args[0]
        self.assertTrue(req.full_url.startswith(papers.API + "?query=sleep&"))
        self.assertEqual(req.headers, {"User-agent": "health-dashboard"})


class Dashboard(unittest.TestCase):
    def setUp(self):
        files = [ge.path(f"{t}.csv") for t in dashboard.TABLES]
        files += [ge.path("daily_export_state.json"), papers.PAPERS_JSON, dashboard.DASHBOARD]
        remove(*files)
        self.addCleanup(remove, *files)

    def embedded(self):
        with open(dashboard.DASHBOARD, encoding="utf-8") as f:
            page = f.read()
        return page, json.loads(re.search(r'id="payload">(.*?)</script>', page, re.DOTALL)[1])

    def test_cells_are_numbers_text_or_null(self):
        self.assertEqual([dashboard.cell("x", v) for v in ("5", "5.5", "", None, "nan", "07:15")],
                         [5, 5.5, None, None, None, "07:15"])
        self.assertEqual(dashboard.cell("activity_id", "123"), "123")
        self.assertEqual(dashboard.cell("notes", "120"), "120")

    def test_every_csv_is_embedded_and_missing_ones_are_empty(self):
        ge.write_csv(ge.BP_CSV, ge.BP_COLS, [{"date": "2026-03-10", "systolic": "120"}])
        ge.save_state(ge.path("daily_export_state.json"), {"generated_at": "2026-03-10T09:00:00"})
        dashboard.build(["Heads up"])
        _, data = self.embedded()
        self.assertEqual(set(data["tables"]), set(dashboard.TABLES))
        self.assertEqual(data["tables"]["blood_pressure"]["rows"][0][:3], ["2026-03-10", None, 120])
        self.assertEqual(data["tables"]["run_laps"], {"cols": [], "rows": []})
        self.assertEqual((data["notices"], data["synced_at"], data["paper_days"]),
                         (["Heads up"], "2026-03-10T09:00:00", []))

    def test_tables_cover_every_csv_the_exporter_writes(self):
        written = {v for v in vars(ge).values() if isinstance(v, str) and v.endswith(".csv")}
        for d in (ge.SWIM, ge.CYCLE, ge.RUN, ge.WALK):
            written |= {d["summary_csv"], d["parts_csv"]}
        self.assertEqual({os.path.basename(p) for p in written},
                         {f"{t}.csv" for t in dashboard.TABLES})

    def test_text_in_the_data_cannot_close_the_script_block(self):
        nasty = "</script><script>alert(1)</script>"
        ge.write_csv(ge.BP_CSV, ge.BP_COLS, [{"date": "2026-03-10", "notes": nasty}])
        dashboard.build()
        page, data = self.embedded()
        self.assertNotIn("alert(1)</script>", page)
        self.assertIn(nasty, data["tables"]["blood_pressure"]["rows"][0])

    def test_the_page_can_load_and_send_nothing_and_only_the_owner_can_read_it(self):
        dashboard.build()
        page, _ = self.embedded()
        self.assertIn("default-src 'none'", page)
        self.assertNotRegex(page, r"<(?:link|img|iframe)|\bsrc=|@import|url\(|innerHTML|fetch\(")
        self.assertEqual(os.stat(dashboard.DASHBOARD).st_mode & 0o777, 0o600)


class Morning(unittest.TestCase):
    def setUp(self):
        self.plist = ge.path("job.plist")
        self.addCleanup(remove, self.plist)
        for target, name, new in ((morning, "PLIST", self.plist), (morning.ge, "log", mock.Mock()),
                                  (morning.dashboard, "show", mock.Mock()),
                                  (morning.papers, "refresh", mock.Mock()),
                                  (morning.dashboard, "build", mock.Mock(return_value="page"))):
            patch = mock.patch.object(target, name, new)
            patch.start()
            self.addCleanup(patch.stop)

    def runs(self, *codes):
        """Replace subprocess.run with one that returns these exit codes in turn."""
        out = [types.SimpleNamespace(returncode=c, stderr="refused", stdout="") for c in codes]
        patch = mock.patch.object(morning.subprocess, "run", side_effect=out)
        self.addCleanup(patch.stop)
        return patch.start()

    def test_a_good_morning_syncs_then_opens_the_page_without_notices(self):
        run = self.runs(0)
        self.assertTrue(morning.run())
        self.assertEqual(run.call_args.args[0][-3:], ["all", "update", "-q"])
        morning.dashboard.build.assert_called_once_with([])
        morning.dashboard.show.assert_called_once_with("page")

    def test_a_failed_sync_is_retried(self):
        run = self.runs(1, 0)
        self.assertTrue(morning.sync())
        self.assertEqual(run.call_count, 2)

    def test_failures_become_notices_and_the_page_is_still_shown(self):
        self.runs(*[1] * morning.SYNC_TRIES)
        morning.papers.refresh.side_effect = urllib.error.URLError("down")
        self.assertFalse(morning.run())
        self.assertEqual(len(morning.dashboard.build.call_args.args[0]), 2)
        morning.dashboard.show.assert_called_once()

    def test_schedule_writes_the_job_and_loads_it(self):
        run = self.runs(0, 0)
        with contextlib.redirect_stdout(io.StringIO()):
            morning.main(["schedule", "9:05"])
        with open(self.plist, "rb") as f:
            job = plistlib.load(f)
        self.assertEqual(job["StartCalendarInterval"], {"Hour": 9, "Minute": 5})
        self.assertEqual(job["ProgramArguments"][1:], ["run", "morning.py"])
        self.assertEqual([c.args[0][1] for c in run.call_args_list], ["bootout", "bootstrap"])

    def test_a_bad_time_or_a_refused_job_is_an_error(self):
        for bad in ("25:00", "9", "09:60"):
            with self.subTest(bad), self.assertRaises(SystemExit):
                morning.schedule(bad)
        self.runs(0, 1)
        with self.assertRaisesRegex(SystemExit, "refused"):
            morning.schedule("09:30")

    def test_unschedule_removes_the_job(self):
        self.runs(0)
        with open(self.plist, "w") as f:
            f.write("x")
        with contextlib.redirect_stdout(io.StringIO()):
            morning.main(["unschedule"])
        self.assertFalse(os.path.exists(self.plist))

    def test_an_unknown_command_shows_the_help(self):
        with self.assertRaisesRegex(SystemExit, "Morning routine"):
            morning.main(["what"])


if __name__ == "__main__":
    unittest.main()
