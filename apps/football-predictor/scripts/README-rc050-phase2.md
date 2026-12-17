# RC 0.5.0 Phase 2 — shadow launch contract

Phase 2 is a separate Windows-only formal dispatcher. It does not open or
migrate a Phase 1 or production ledger. The checked-in registration is
disabled and contains no approved source, storage path or principal. No
scheduled task is provisioned by this repository.

## Receipt handoff

The sender stages each package under `<landing>/<source_name>/<receipt_id>/`.
The separately ACL-protected `<trust>/<receipt_id>.json` is supplied by the
authorized verifier, not by reading a checksum from the untrusted landing.
It has `schema: "rc050-phase2-transfer-v1"`, `source_name`, `receipt_id`,
`evidence_manifest_sha256`, and `bundles`, an object mapping any of
`fixtures`, `history`, `results` to that role's manifest SHA-256.

- `evidence/manifest.json` uses `rc050-evidence-v1`: `source_name`,
  `retention_reference`, `captures[]` entries with `file: "raw/<sha256>"`,
  `sha256`, `size_bytes`, `source_name`, `source_url`, `collected_at` in UTC,
  and `capture_method`. Phase 2 checks every named artifact before publishing
  the receipt marker. Sporttery requires `windows_local`; the dispatcher
  performs no network access. Only the synthetic smoke accepts synthetic
  capture data.
- `<role>/manifest.json` and the referenced CSV/artifacts follow
  [`rc050-local-v1`](README-rc050.md). `history` and `results` are
  `kind: "results"`, `fixtures` is `kind: "fixtures"`. The role artifacts
  must match the captured bytes and the source, URL, UTC timestamp and
  capture method in the evidence manifest. `history` is an explicit
  historical input channel; it is not assembled from the target settlement
  ledger. Each forecast additionally excludes that exact target key and
  all rows not known strictly before cutoff.
- A capture with trustworthy diagnostics but no trusted 90-minute
  completion can arrive with `"bundles": {}`. It produces no normalized
  match. Do not copy planned kickoff, a guessed end, or an HT first-seen
  timestamp into `completed_at`. Keep legitimate corrections as new
  publications/receipts, not edits to past files.

The source producer's `verify --linked` describes its complete-label
export. Phase 2 calls the source module's raw evidence verifier for J.League
and Windows Sporttery, then validates each normalized role independently.
Trustworthy FT without target HT can enter H/D/A, score, and totals; it is
never eligible for HTFT. FT with no trustworthy actual full-time timestamp
enters none of the four lines.

`sync` imports these local handoffs and retains source bytes and their
manifests. It does not upload a prediction/settlement database or traverse a
website. `fixtures` promotes fixture/history inputs; `predict` reads only
those inputs and their commitment hashes, not `settlements/` or the results
database. `results` is the only task admitting target scores. `quality`
checks event liveness and latest retained raw evidence for every approved
source. `evaluate` emits only coverage when a line is open, and persists the
closed line's report once. Scheduler stdout/audit gets coverage, not report
metrics. No public per-match predictions are exposed.

## Launch authority, storage and tasks

Only an operator authorized on the target host should prepare an empty,
dedicated local NTFS storage root with `v050_rc_phase2.py prepare-storage
--root C:\… --storage-id <id>` after approval. Keep it separate from
application, landing and trust directories, and keep immutable data across
run retries. It contains `raw_sources/`, `fixtures/`, `predictions/`,
`settlements/`, `evaluations/`, `ledger/`, and `manifests/`. The underlying
filesystem must support same-volume hard links for no-overwrite publication.

`v050_rc_phase2.py fingerprint` prints the hashes to be approved on the
exact host/runtime. Fill a local registration based on the disabled example
only after approval. Its independently provided SHA-256 is
`FOOTBALL_RC050_AUTH_SHA256`. It binds the runtime, catalogue bytes, approved
storage marker, transfer/trust roots, at least one exact qualified
country/league/source key, an approval interval and a per-task grant. A
task without its own grant cannot run; unrelated tasks may remain disabled.
For each qualification put the independently verified
`<trust>/qualifications/<qualification_evidence_sha256>.json` with
`schema: "rc050-phase2-qualification-v1"`, `status: "qualified"`, exact
`country`, `league_id`, `source_name`, HTTPS host allowlist `hosts`,
`verified_at`, `evidence_references`, and `verified_fields`: each field
required by the source catalogue mapped to an evidence reference. A
candidate catalogue is not an approval. No rule auto-promotes candidates
or synthetic fixtures.

On Windows, verify separate least-privilege SIDs; `predict` must not share
the identity of `sync`, `results`, or `evaluate`. In addition to the SID
check, the operator must grant only the needed filesystem access. Do not
give prediction users read access to `settlements/`, its SQLite state, or
`evaluations/`. Protect original evidence, manifests and trusted hashes
against edits by untrusted producers. `quality` needs read access to task
events and latest raw captures. Provision write access only for each
role's append locations and the common audit/authorization manifest
locations. Verify ACLs on the real host, including Scheduler's logon type.

Use the [Windows preview instructions](windows/rc050-phase2/README.md).
The XML previews are disabled and independent. No registration or task
action occurs during preview or native in-memory parsing. Actual `run-task`
requires `FOOTBALL_RC050_ENABLED=1`, an independently verified unexpired
registration, approved SID and storage, and the qualified sources before it
can access staged work. With the switch absent it returns `DISABLED`
before reading any registration. Renewing authorization without changing
the cohort inputs does not reset the protocol clock. A larger approved
scope can append newly qualified sources to the same ledger. The local
append record pins the approved registration SHA-256, qualification and
effective UTC observed by the runner. Existing mappings cannot be
removed/replaced, the original cohort start is unchanged, and only
forecasts with cutoff at or after their qualification became effective
and subsequent kickoff may count. Pause scheduling before swapping the
approved registration and rerun the gates; a revoked source must not
continue running. No model metrics govern source admission.

### Optional Windows-only Sporttery diagnostic hook

The receipt tool `pack-windows` only packages already saved raw responses;
it has no network fetcher or verified result exporter. The Project has a
separate previously approved Windows-only `run_local_collector.bat` whose
allowlisted `zqszsc-page` is a sales-schedule probe, not the result feed.
If an authorized operator needs that one diagnostic probe, enable it
**separately** in the approved registration's `windows_capture`
(`authorized: true`, `source_id: "zqszsc-page"`). It additionally needs
an active explicit Sporttery qualification and sync principal. No
scheduled action launches it.

On the approved Windows host only, under the approved sync identity:

```powershell
$validation = & py -3 .\scripts\v050_rc_phase2.py windows-capture-preflight --registration $ApprovedRegistration
if ($LASTEXITCODE -ne 0) { throw 'Windows capture authorization rejected' }
$check = ($validation -join [Environment]::NewLine) | ConvertFrom-Json
if ($check.status -ne 'READY' -or $check.source_id -ne 'zqszsc-page') { throw 'Windows capture is disabled' }
& (Join-Path $ApprovedLegacyRoot 'run_local_collector.bat') --source-id zqszsc-page --data-root $ApprovedDiagnosticRoot
```

Preflight makes no network request and does not start the collector. Keep
the diagnostic output root persistent so the approved legacy collector's
circuit breaker is retained. The final line is an explicit manual,
approved diagnostic action; it must not be used in Linux or a new
automatic task. A sales-page shell, a transport error or a diagnostic
timestamp is not a trusted actual result or its regulatory-time completion.
Once a properly captured result is independently verified, use the
existing offline bundle/handoff documented in
[`README-rc050-sources.md`](README-rc050-sources.md).

Each task has a crash-releasing lock, immutable outcome/event files under
`ledger/events/<task>`, and failures recorded under `ledger/alerts/<task>`
before a nonzero exit when authorized storage is available. The disabled
XML defines Scheduler retries; there is no unbounded retry loop inside the
dispatcher. Failures before safe storage is validated are stderr/Last Run
Result only. `quality` writes last-success summaries and flags stale tasks
or missing verified captures. Alerts are local; no unsolicited external
notification is sent.

## Independent thresholds and test

The pinned protocol starts the next complete Beijing day after first
authorized registration. No fixed duration. H/D/A 500/8/2, HTFT 300/6/2,
exact scores 500/8/2, total goals 500/8/2 (common settled matches, distinct
qualified country-league keys, distinct Beijing kickoff months).
The first committed crossing batch seals an eligible leaf only. Later
corrections may help a still-open leaf, never change a closed leaf.
Exact-score support is 0..20 per side; outside-support actuals are recorded
as coverage exclusions. Total goals uses 0..6 and `7+`. Each line reports
Log Loss, Brier, RPS and 0.10/0.05 calibration only after its own seal.
See the report for the agreed class orders.

The default HTFT option privately locks a historical, pre-kickoff
probability only after 30 valid history matches. Settlement cannot create or
recompute it. A match with missing/invalid target HT is excluded from all
formal nine-grid evaluation and no official nine-grid is published for it.
If private computation itself is disallowed by deployment policy, the
protocol supports `htft: "disabled"` in a newly approved, separate
registration; it cannot be changed in an existing ledger.

Isolated local checks (temporary smoke files only; no operator registration,
task launch or network):

```sh
PYTHONPATH=backend python3 scripts/v050_rc_phase2_smoke.py
PYTHONPATH=backend python3 -m pytest -q
```

The source CLI can generate a separate, explicitly synthetic receipt:

```sh
export PYTHONPATH=backend
scratch=$(mktemp -d)
capture=$(python3 scripts/v050_rc_sources.py smoke --inbox "$scratch")
expected=$(printf '%s\n' "$capture" | python3 -c 'import json,sys; print(json.load(sys.stdin)["manifest_sha256"])')
python3 scripts/v050_rc_phase2_smoke.py \
  --source-manifest "$scratch/jleague_data_site/synthetic-source-smoke/evidence/manifest.json" \
  --expected-manifest-sha256 "$expected"
```

This second smoke uses the same sync, fixture and settlement stages. The
producer's combined synthetic receipt already contains a settled result
when received; its past fixture is correctly refused a retroactive
forecast. This test harness supplies a synthetic sideband only. It never
grants formal authorization; on a formal host neither capture bytes nor
normalized bundle hashes are self-authorized.
