# 0.5.0-RC shadow runner

This is a local, opt-in shadow runner. `PredictMatch`, production imports, model
tables and existing predictions are unchanged. Run from `apps/football-predictor`
with `PYTHONPATH=backend` and the app's Python dependencies installed.

```sh
PYTHONPATH=backend python3 scripts/v050_rc_smoke.py
PYTHONPATH=backend python3 scripts/v050_rc_smoke.py --seal
PYTHONPATH=backend python3 scripts/v050_rc.py verify-research /path/to/project-store
```

The smoke uses labeled synthetic files, never counts as a formal sample, and
requires no network or production database. Once approved data and a dedicated
job are available, the same commands can be scheduled independently:

```sh
PYTHONPATH=backend python3 scripts/v050_rc.py init --mode formal \
  --db /shadow/rc050-study.sqlite3 --research-root /path/to/project-store \
  --sources /shadow/league-sources.json
FOOTBALL_RC050_ENABLED=1 PYTHONPATH=backend python3 scripts/v050_rc.py collect \
  --db /shadow/rc050-study.sqlite3 --fixtures /capture/fixtures.json --history /capture/history.json
PYTHONPATH=backend python3 scripts/v050_rc.py settle \
  --db /shadow/rc050-study.sqlite3 --actuals /capture/results.json
PYTHONPATH=backend python3 scripts/v050_rc.py status --db /shadow/rc050-study.sqlite3
PYTHONPATH=backend python3 scripts/v050_rc.py verify-run --db /shadow/rc050-study.sqlite3
PYTHONPATH=backend python3 scripts/v050_rc.py evaluate --db /shadow/rc050-study.sqlite3
```

`collect` exits without reading input or opening the ledger unless enabled.
Repeat with current fixture and **cumulative verified result versions**. It
only issues for matches within 24 hours, with `cutoff <= issued_at < kickoff`.
The first frozen prediction (or cold-start abstention) is immutable; reschedules
after a freeze are recorded and mismatched results are not scored. A skipped
or already-started match cannot be recreated from a result. `settle` appends
separate verified result versions. Only the exact latest unambiguous version
can count toward coverage. `status` and pre-seal `evaluate` return counts only;
they never run the performance evaluator.
Keep the raw evidence and ledger persistent and restrict access to settlement
data during the lock. The clock override is synthetic-only.

The formal league map is a JSON list of objects with `country`, `league_id`,
and `source_name`, one official source per exact national league, at least
eight before registration. `init` pins code, runtime versions, the research
input hash seal, and the raw bytes and SHA-256 of all five
`configs/models/*.v1.json` files and `configs/protocols/v050-rc.v2.json`.
Those files are executable inputs. Even whitespace changes reject an existing
ledger until the pinned files are restored. An existing ledger is never reset
by `init`; the older RC ledger format is not reopened under this protocol.

The cohort starts on the next full Beijing calendar day after registration.
It has no preassigned end day or settlement grace deadline. Continue collecting
while there are fewer than 500 common, settled H/D/A matches, 8 exact national
league keys, or 2 Beijing kickoff months. The first settlement batch that
meets all three minima seals **the entire batch** in the same SQLite transaction
(so CSV order cannot decide which matches count), including forecast and
settlement hashes and the exact common fixture IDs. Then no forecast, snapshot,
or settlement can be appended. `evaluate` computes and writes one report;
repeat calls return that exact cached report.

Promotion still requires paired Log Loss improvement ≥2 SE and no loss of
goal-interval hits. Shared DC intervals are monitored but do not produce an
Elo-specific interval test; an Elo arm cannot pass the full promotion rule.
No automatic promotion is implemented.

## Local input contract

Use the existing local-file export path; the RC extension does not reuse
production's loose date or modification-time fallbacks. Each bundle is a
JSON manifest with:

- `schema: "rc050-local-v1"`, `mode: "formal"` or `"synthetic"`, and `kind:
  "fixtures"` or `"results"`.
- `table: {"file":"<normalized.csv>","sha256":"<hex>"}`.
- `artifacts`: a list of raw captures, each with `file`, `sha256`,
  `source_name`, `source_url`, and offset-aware `collected_at` of the
  original capture. For `sporttery_windows` use `capture_method:
  "windows_local"`; cloud does not request the site. `jleague_data_site`
  accepts the official Data Site hostname and checks `match_card_id` in a
  card URL when present.

CSV columns common to both types: `country,league_id,season_id,source_name,
source_match_id,home_team_id,away_team_id,match_date,kickoff_at,
match_timezone,source_sha256,status`. Use authoritative league, season,
match and team IDs, not matching by name or guessing from kickoffs. Scoreless
fixtures use `SCHEDULED`. `FINAL_90` result rows additionally require
`completed_at,available_at,ft_home,ft_away,ht_home,ht_away`; blank HT is
valid as missing, not zero. Both timestamps need evidence and an explicit
UTC offset. `available_at` is the publication/first verified observation of
that result version, including any associated HT label. Do not copy a
fixture clock or derive a completion time from standard match duration.
`kickoff_at` must agree with the written match day and IANA `match_timezone`.
Checksums verify local evidence integrity and association, not the truth
of a publisher claim; the exporter is responsible for matching raw fields
and documenting actual observation times.

The shared history snapshot admits only verified 90-minute results whose
completion, result availability and capture are strictly before cutoff.
Elo uses the retained history ordered by proven result publication (if only
first observation is provable, use that time), with simultaneous updates in
a timestamp batch; calendar-day DC and single α additionally
exclude the fixture's league-local calendar day as in 0.4.4. Exact-key
ambiguities and missing timestamps fail closed. No result or HT label of
the target is accepted by the fixture interface.
