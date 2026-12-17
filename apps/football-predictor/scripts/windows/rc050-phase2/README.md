# RC 0.5.0 Phase 2 — Windows Task Scheduler previews

`generate_tasks.py` writes six disabled Task Scheduler XML files. Run it with
Python 3.11+ on Linux or Windows. It does not import the dispatcher, read the
registration, run actions, or contact Task Scheduler. Windows paths and the
SID are validated syntactically; the operator must verify they exist and
match the approved runtime, registration, and Windows account on the target.

From `apps/football-predictor`, for example (Linux shell; all values are
placeholders, not a launch schedule):

```sh
python3 scripts/windows/rc050-phase2/generate_tasks.py \
  --python-exe 'C:\Approved Runtime\venv\Scripts\python.exe' \
  --app-dir 'C:\Approved Apps\football-predictor' \
  --registration 'D:\Approved Shadow\phase2-registration.json' \
  --principal-sid 'S-1-5-21-111-222-333-1001' \
  --predict-sid 'S-1-5-21-111-222-333-1002' \
  --start-boundary '2027-01-15T08:00:00+08:00' \
  --fixtures-minutes 120 --predict-minutes 10 --results-minutes 120 \
  --quality-minutes 30 --evaluate-minutes 60 --sync-minutes 30 \
  --output-dir ./rc050-phase2-preview
```

Use a new local output directory. The fixed names are
`Football-RC050-Phase2-{fixtures,predict,results,quality,evaluate,sync}`;
each `.xml` has a matching task URI and one indefinitely repeating time
trigger. The start boundary includes an explicit UTC offset or `Z`, and each
interval is independent (1 to 44,640 whole minutes). Tasks do not depend on
each other or imply a run order. `IgnoreNew` applies to overlapping launches
of the **same** task. A missed start can run later (`StartWhenAvailable`),
and Scheduler is configured for up to three failure retries five minutes apart.

Each action runs the approved Python executable directly, with the app
directory as its working directory and arguments equivalent to:

```text
<APP>\scripts\v050_rc_phase2.py run-task --registration <approved Windows path> --task <task>
```

There is no shell, output redirection, or Scheduler environment wrapper.
The dispatcher sets the backend path and owns per-task logs: events under
`<registered storage root>\ledger\events\<task>\` and failures that can
reach approved storage under `ledger\alerts\<task>\`. Check Task Scheduler
history and Last Run Result for launch failures that never reached the dispatcher.

On an authorized Windows read-only verification host, use a scratch copy of
the previews. These commands do not call `Register-ScheduledTask` or execute
any of the task actions:

```powershell
& .\scripts\windows\rc050-phase2\validate_previews.ps1 -PreviewDirectory .\rc050-phase2-preview -WhatIf
& .\scripts\windows\rc050-phase2\validate_previews.ps1 -PreviewDirectory .\rc050-phase2-preview
```

`-WhatIf` checks XML and reports the intended native validation without
connecting to Task Scheduler. Without `-WhatIf`, the script connects to
the local Scheduler and assigns XML to six **unregistered in-memory**
`TaskDefinition` objects; it also checks that each stays disabled.

After explicit approval, an operator may import the XMLs manually and
confirm they are still disabled. Verify each principal matches that task's
approved `windows_sid`. Use `--<task>-sid` for any task whose SID differs
from the common `--principal-sid`, or supply all six task SIDs individually.
Phase 2 requires that `predict` run under a different SID from `results`,
`evaluate`, and `sync`, with no filesystem read access to `settlements/`
or evaluation reports.
All tasks use `LeastPrivilege`; use an approved non-admin account. The
default `InteractiveToken` needs the user already logged on. The opt-in
`--logon-type S4U` does not store a password, but does not support network
access or encrypted files; use it only if the approved workflow needs neither.

Keep the tasks disabled until launch is explicitly authorized. Provision
`FOOTBALL_RC050_ENABLED=1` and `FOOTBALL_RC050_AUTH_SHA256` (the approved
registration's SHA-256) in the approved task user's or system environment
on the Windows host. Verify that the task's session sees the provisioned
values before enabling it. Neither value, credentials, nor the registration
contents belong in the XML. Importing the XML alone does not enable the
task or authorize the dispatcher. To pause scheduling, disable the tasks
in Task Scheduler.
