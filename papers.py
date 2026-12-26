"""
Research picks for the dashboard: recent, high-evidence health papers from Europe PMC.

Privacy: the only thing sent is a fixed search text from TOPICS plus a date range. Topics
rotate by calendar date alone — never by your readings — so a request says nothing about you.

  uv run papers.py        # refresh today's picks in data/papers.json (once a day)
"""
import html
import json
import math
import re
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import garmin_export as ge

PAPERS_JSON = ge.path("papers.json")
API = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
PER_DAY = 4                 # new papers a day, one per topic; plus one landmark paper
NEW_DAYS = 240              # how far back "new" reaches
LANDMARK_YEARS = 10
HISTORY_DAYS = 30           # earlier picks kept for the dashboard
CONCLUSION_CHARS = 420

# key -> (label, title search). Phrases are matched in the title, so a pick is about the topic.
TOPICS = {
    "sleep": ("Sleep", '(TITLE:"sleep duration" OR TITLE:"sleep quality" OR TITLE:"sleep regularity" OR TITLE:"insomnia")'),
    "hrv": ("Heart rate variability", '(TITLE:"heart rate variability" OR TITLE:"resting heart rate")'),
    "blood_pressure": ("Blood pressure", '(TITLE:"blood pressure" OR TITLE:"hypertension") AND (TITLE:"exercise" OR TITLE:"lifestyle" OR TITLE:"diet" OR TITLE:"sodium" OR TITLE:"home")'),
    "fitness": ("Cardio fitness", '(TITLE:"cardiorespiratory fitness" OR TITLE:"VO2max" OR TITLE:"aerobic capacity" OR TITLE:"interval training")'),
    "steps": ("Walking and steps", '(TITLE:"daily steps" OR TITLE:"step count" OR TITLE:"walking" OR TITLE:"sedentary")'),
    "weight": ("Weight and body composition", '(TITLE:"weight loss" OR TITLE:"body composition" OR TITLE:"visceral fat" OR TITLE:"weight management")'),
    "endurance": ("Endurance training", '(TITLE:"swimming" OR TITLE:"swimmers" OR TITLE:"cycling performance" OR TITLE:"cycling training" OR TITLE:"cyclists" OR TITLE:"running" OR TITLE:"runners" OR TITLE:"endurance")'),
    "recovery": ("Stress and recovery", '(TITLE:"recovery" OR TITLE:"stress" OR TITLE:"mindfulness") AND (TITLE:"exercise" OR TITLE:"athletes" OR TITLE:"physical activity" OR TITLE:"training")'),
    "nutrition": ("Nutrition", '(TITLE:"mediterranean diet" OR TITLE:"protein intake" OR TITLE:"dietary" OR TITLE:"fasting") AND (TITLE:"adults" OR TITLE:"mortality" OR TITLE:"cardiovascular" OR TITLE:"cardiometabolic")'),
    "strength": ("Strength", '(TITLE:"resistance training" OR TITLE:"strength training" OR TITLE:"muscle strength")'),
}
EVIDENCE = ('(PUB_TYPE:"meta-analysis" OR PUB_TYPE:"systematic review" '
            'OR PUB_TYPE:"randomized controlled trial")')
# Animal work, groups a general adult reader isn't in, study plans and withdrawn papers.
EXCLUDE = " ".join(f'NOT TITLE:"{w}"' for w in (
    "mice", "rats", "children", "pediatric", "infants", "adolescents", "pregnancy", "pregnant",
    "patients", "cancer", "tumour", "dialysis", "stroke", "schizophrenia", "psychopathology",
    "anorexia", "substance use", "spinal cord", "parkinson's", "alzheimer's", "covid-19", "pandemic",
    "healthcare workers", "nursing", "terrestrial", "protocol", "retracted", "retraction",
    "corrigendum", "correction", "homeopathic"))
# Shown label by publication type, strongest evidence first, with its ranking weight.
STUDY_TYPES = (("meta-analysis", "Meta-analysis", 3.0), ("systematic review", "Systematic review", 2.0),
               ("randomized controlled trial", "Randomised trial", 2.0))


def topics_for(day, n=PER_DAY):
    """Today's topics: a window that moves through TOPICS with the date and nothing else."""
    keys = list(TOPICS)
    start = day.toordinal() * n
    return [keys[(start + i) % len(keys)] for i in range(n)]


def build_query(topic, start, end):
    return (f"{TOPICS[topic][1]} AND {EVIDENCE} AND SRC:MED AND HAS_ABSTRACT:Y AND LANG:eng "
            f"AND FIRST_PDATE:[{start} TO {end}] {EXCLUDE}")


def search(query):
    """Most-cited matches first, as Europe PMC returns them."""
    params = urllib.parse.urlencode({"query": query, "format": "json", "resultType": "core",
                                     "pageSize": 50, "sort": "CITED desc"})
    req = urllib.request.Request(f"{API}?{params}", headers={"User-Agent": "health-dashboard"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r).get("resultList", {}).get("result", [])


def plain(text):
    """Text of an API string: no markup, single spaces."""
    # unescaped first: some titles arrive with their tags escaped. A bare "p < 0.05" is no tag.
    return " ".join(re.sub(r"</?[a-zA-Z][^>]*>", " ", html.unescape(text or "")).split())


def conclusion(abstract):
    """The authors' conclusion when the abstract labels one, else its closing sentences."""
    m = re.search(r"<h4>\s*[^<]*(?:conclusion|interpretation)[^<]*</h4>(.*?)(?:<h4>|$)",
                  abstract or "", re.IGNORECASE | re.DOTALL)
    text = plain(m.group(1)) if m else " ".join(re.split(r"(?<=[.!?])\s+", plain(abstract))[-2:])
    if len(text) <= CONCLUSION_CHARS:
        return text
    return text[:CONCLUSION_CHARS].rsplit(" ", 1)[0] + "…"


def study_type(r):
    """(label, weight) of the strongest evidence type a result carries."""
    types = {t.lower() for t in (r.get("pubTypeList") or {}).get("pubType", [])}
    return next(((label, w) for key, label, w in STUDY_TYPES if key in types), ("Study", 0.0))


def score(r, today):
    """Evidence type plus citations per month since publication, so new papers can compete."""
    published = date.fromisoformat(r.get("firstPublicationDate") or today.isoformat())
    months = max((today - published).days / 30, 1)
    return study_type(r)[1] + 2 * math.log1p(r.get("citedByCount", 0) / months)


def paper(r, topic, landmark=False):
    """What the dashboard keeps of one search result. Links are built here, never taken over."""
    ref = str(r.get("id", ""))
    doi = r.get("doi")
    link = (f"https://doi.org/{urllib.parse.quote(doi, safe='/')}" if doi
            else f"https://europepmc.org/article/MED/{urllib.parse.quote(ref)}")
    journal = ((r.get("journalInfo") or {}).get("journal") or {}).get("title", "")
    return {"id": ref, "topic": topic, "topic_label": TOPICS[topic][0], "landmark": landmark,
            "title": plain(r.get("title")).rstrip("."), "journal": plain(journal),
            "published": r.get("firstPublicationDate", ""), "type": study_type(r)[0],
            "citations": r.get("citedByCount", 0), "open_access": r.get("isOpenAccess") == "Y",
            "conclusion": conclusion(r.get("abstractText")), "url": link}


def best(results, seen, today):
    """The top-scoring result not shown before, or None."""
    fresh = [r for r in results if str(r.get("id")) not in seen]
    return max(fresh, key=lambda r: score(r, today), default=None)


def pick(day, seen):
    """Today's papers: one new one per topic, then one landmark on the first topic."""
    topics = topics_for(day)
    jobs = [(t, day - timedelta(days=NEW_DAYS), False) for t in topics]
    jobs.append((topics[0], day - timedelta(days=365 * LANDMARK_YEARS), True))
    queries = [build_query(topic, start.isoformat(), day.isoformat()) for topic, start, _ in jobs]
    with ThreadPoolExecutor(len(jobs)) as pool:         # each search can take several seconds
        answers = list(pool.map(search, queries))
    out = []
    for (topic, _, landmark), results in zip(jobs, answers, strict=True):
        r = best(results, seen | {p["id"] for p in out}, day)
        if r:
            out.append(paper(r, topic, landmark))
    return out


def refresh(day=None):
    """Update data/papers.json once a day. A failed search raises and leaves the file as it was."""
    day = day or date.today()
    state = ge.load_state(PAPERS_JSON, {"seen": [], "days": []})
    if any(d["date"] == day.isoformat() for d in state["days"]):
        return state
    picks = pick(day, set(state["seen"]))
    if picks:
        state = {"seen": state["seen"] + [p["id"] for p in picks],
                 "days": ([{"date": day.isoformat(), "papers": picks}] + state["days"])[:HISTORY_DAYS]}
        ge.save_state(PAPERS_JSON, state)
    return state


if __name__ == "__main__":
    try:
        for entry in refresh()["days"][:1]:
            for p in entry["papers"]:
                print(f"{p['topic_label']}: {p['title']} ({p['journal']}, {p['published']})")
    except OSError as e:
        sys.exit(f"Paper search failed: {e}")
