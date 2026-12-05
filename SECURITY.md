# Security

## Reporting a vulnerability

Please report security problems **privately** through GitHub's private vulnerability
reporting: open the repository's **Security** tab and choose **Report a vulnerability**
(<https://github.com/ecukalla/garmin-training-export/security/advisories/new>).
Don't open a public issue or pull request for them.

This is a personal, single-maintainer project, so only the latest `main` is supported
and fixes land there. Expect an answer on a best-effort basis.

## Scope

- **In scope:** `garmin_export.py`, `cycle_probe.py`, the tests and the GitHub Actions
  workflow in this repository.
- **Upstream:** problems in the Garmin client library belong to
  [python-garminconnect](https://github.com/cyberjunky/python-garminconnect); problems
  in Garmin Connect itself belong to Garmin.

## Never share tokens or exported data

The exporter signs in with saved Garmin login tokens (`garmin_tokens.json` in
`~/.garminconnect`, or wherever `GARMINTOKENS` points) and writes personal health data
to `data/`. Both are git-ignored. Never paste them, or logs that contain them, into an
issue, pull request or discussion.

If a token was exposed anyway, delete the token store and sign in again
(see [Authentication](README.md#authentication)), and change your Garmin password.
