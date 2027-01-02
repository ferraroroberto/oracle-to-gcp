#Requires -Version 5.1
<#
.SYNOPSIS
    Pre-ship verification gate for Oracle to GCP. One pass/fail pipeline.

.DESCRIPTION
    Runs, fail-fast, the checks for this Streamlit + Python pipeline prototype.

    Stages:
      1. byte-compile    — every .py under app/ src/ tests/ parses
      2. ruff            — lint the whole repo (rules in pyproject.toml)
      3. docs ratchet    — README.md within 40 KiB and no new history marker (issue
                           reference, dated or changelog heading) in README.md or
                           docs/**/*.md beyond .docs-ratchet-baseline.json. Whole
                           tree, never routed; exit 3 (count not established) is
                           NOT CONFIRMED and fails, never a pass or a skip.
      4. structure ratchet — no file over 1,000 lines, function over 100 lines,
                           directory past 40 modules, src -> app import or root
                           folder outside .fleet.toml shape + extra_roots,
                           beyond .structure-ratchet-baseline.json. Exit 3 (not
                           confirmed) fails like any non-zero exit.
      5. instruction ratchet — no rise in a prompt-audit rule hit count in CLAUDE.md /
                           AGENTS.md beyond .instruction-ratchet-baseline.json, and
                           no instruction file past its size cap. Whole tree, never
                           routed; exit 3 (not confirmed) fails like any non-zero exit.
      6. doc-refs ratchet — no README.md / CLAUDE.md / docs/**/*.md reference to a repo
                           path, python -m module or relative link that does not exist,
                           beyond .doc-refs-ratchet-baseline.json. Whole tree, never
                           routed; exit 3 (not confirmed) fails like any non-zero exit.
      7. dead-code ratchet — no new Python function, class or method that nothing in the
                           tracked tree refers to, beyond .dead-code-ratchet-baseline.json.
                           Whole tree, never routed; exit 3 (not confirmed) fails like any
                           non-zero exit.
      8. static ratchet  — no new duplicated block, unused import or variable, or curated
                           ruff bug/security finding beyond .static-ratchet-baseline.json.
                           Needs npx and ruff; whole tree, never routed; exit 3 (not
                           confirmed) fails like any non-zero exit.
      9. comment ratchet — no file with more #NNN issue references in product-code
                           comments than .comment-ratchet-baseline.json. Whole tree,
                           never routed; exit 3 (not confirmed) fails like any non-zero
                           exit.
     10. conventions ratchet — no Python file with more hits of an enabled rule (the
                           `rules` list in .fleet.toml) than
                           .conventions-ratchet-baseline.json. Whole tree, never routed;
                           exit 3 (not confirmed) fails like any non-zero exit.
     10a. request budget ratchet — no file with more polling or background-loop hits of a
                           rule (fixed-rate poll, short sleep, default-pool use, missing
                           timing middleware) than .request-budget-ratchet-baseline.json.
                           Whole tree, never routed; exit 3 (not confirmed) fails like any
                           non-zero exit.
     10b. runtime write ratchet — no Python file with more write targets resolving under a
                           code folder than .runtime-write-ratchet-baseline.json; a new
                           target it cannot resolve is exit 3 (not confirmed), which fails
                           like any non-zero exit.
     10c. windows-only ratchet — no test module with more unmarked Windows-only API uses
                           (a win32 module, ctypes.windll, os.startfile,
                           subprocess.CREATE_NO_WINDOW, ...) than
                           .windows-only-ratchet-baseline.json; a test that needs Windows
                           carries `windows_only`, which the Mac nightly excludes. Whole
                           tree, never routed; exit 3 (not confirmed) fails like any
                           non-zero exit.
     10d. probe fake ratchet — no declared process/port probe module without a test
                           faking each platform's probe output beyond
                           .ratchets/probe-fake.json, and no probe change without a change
                           to a test that imports it; prints `MAC_NIGHTLY: unverified` for
                           a probe-touching diff. Exit 3 (not confirmed) fails like any
                           non-zero exit.
     10e. personal data ratchet — no tracked file with more local user paths, personal
                           email addresses, owner-handle values or term-list words than
                           .ratchets/personal-data.json; no term list to read is exit 3
                           (not confirmed), which fails like any non-zero exit.
     10f. start here ratchet — docs/start-here.md and docs/quick-reference.md exist, follow the
                           template and hold no template text, and the README links the first;
                           baseline .ratchets/start-here.json. Exit 3 (not confirmed) fails like
                           any non-zero exit.
     10g. port host ratchet — no script or code file with more port, private-host or
                           local-hub literals than .ratchets/port-host.json, outside the
                           resolvers .fleet.toml lists. Exit 3 (not confirmed) fails like
                           any non-zero exit.
     10h. clean tree ratchet — the .fleet.toml `smoke` (one in-process page render) leaves
                           `git status` unchanged beyond .ratchets/clean-tree.json. Exit 3
                           (not confirmed) fails like any non-zero exit.
     11. pytest       — unit tests on every change, then the headless e2e suite
                           (auto-boots Streamlit per its fixture) routed by
                           scripts/classify_e2e.py from the .fleet.toml [e2e] table:
                           a docs-only or non-UI diff skips the browser suite, a
                           diff the table cannot place, no verdict, or CI=true runs
                           the full suite. Bracketed by the runtime write
                           probe (--snapshot before, --probe after): any untracked or
                           ignored file the run left under a code folder fails

    Ruff config lives in pyproject.toml. This script only sequences the tools.
    It anchors to the repo root, so run it from
    anywhere:  & .\scripts\verify-before-ship.ps1

    Verdict line: the last line on stdout is `GATE-RESULT: PASS` or
    `GATE-RESULT: FAIL`, on every path that can still run code. Never pipe the
    gate when its exit code matters (a pipeline reports its last command's
    status, so `... | tail -40` turns a red run green); a caller that cannot
    avoid a pipe asserts on that line. A run with no such line is not a pass.
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"

# gate-verdict:begin
# The verdict is the last stdout line of every path that can still run code. A
# terminating error under the "Stop" preference above would otherwise print to
# stderr only and exit 1, leaving a piped caller an empty, apparently clean run,
# so the trap reports it on stdout first. Exit codes stay 0 (pass) and 1 (fail).
function Write-GateResult($verdict) {
    Write-Host "GATE-RESULT: $verdict"
}

function Complete-Gate([int]$Code) {
    Write-GateResult $(if ($Code -eq 0) { "PASS" } else { "FAIL" })
    exit $Code
}

trap {
    Write-Host ""
    Write-Host "[FAIL] the gate aborted on an unhandled error:" -ForegroundColor Red
    Write-Host ("       {0}" -f $_.Exception.Message) -ForegroundColor Red
    Complete-Gate 1
}

function Invoke-Stage {
    param([string]$Name, [scriptblock]$Body)
    Write-Host ""
    Write-Host ">> $Name" -ForegroundColor Cyan
    & $Body
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[FAIL] $Name (exit $LASTEXITCODE)" -ForegroundColor Red
        Complete-Gate 1
    }
    Write-Host "[PASS] $Name" -ForegroundColor Green
}
# gate-verdict:end

Set-Location (Join-Path $PSScriptRoot "..")

$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "[FAIL] .venv not found at $py" -ForegroundColor Red
    Write-Host "       Create it and run: $py -m pip install -r requirements.txt" -ForegroundColor Red
    Complete-Gate 1
}

# Re-runs this script under the shared box lock and exits with its code. The
# gate itself only ever exits 0 or 1, so the helper's exit 3 ("lock not taken in
# time") cannot be confused with it.
. (Join-Path $PSScriptRoot "box_lock_gate.ps1"); Enter-BoxLockGate

Invoke-Stage "byte-compile"                       { & $py -m compileall -q app src tests }
Invoke-Stage "ruff"                               { & $py -m ruff check . }
# The wrapper maps the script's exit 3 to NOT CONFIRMED (tests/unit/gate/test_docs_ratchet_gate.py
# pins it); call it, never fleet_ratchets.docs_ratchet directly.
Invoke-Stage "docs ratchet"                       { & $py -m scripts.docs_ratchet_gate }
# Invoke-Stage fails on any non-zero exit, so the script's exit 3 (NOT CONFIRMED)
# fails the gate instead of passing.
Invoke-Stage "structure ratchet"                  { & $py -m fleet_ratchets.structure_ratchet }
Invoke-Stage "instruction ratchet"                { & $py -m fleet_ratchets.instruction_ratchet }
Invoke-Stage "doc-refs ratchet"                   { & $py -m fleet_ratchets.doc_refs_ratchet }
Invoke-Stage "dead-code ratchet"                  { & $py -m fleet_ratchets.dead_code_ratchet }
Invoke-Stage "static ratchet"                     { & $py -m fleet_ratchets.static_ratchet }
Invoke-Stage "comment ratchet"                    { & $py -m fleet_ratchets.comment_ratchet }
Invoke-Stage "conventions ratchet"                { & $py -m fleet_ratchets.conventions_ratchet }
Invoke-Stage "design lint ratchet" { & $py -m fleet_ratchets.design_lint_ratchet }
Invoke-Stage "request budget ratchet"             { & $py -m fleet_ratchets.request_budget_ratchet }
Invoke-Stage "runtime write ratchet" { & $py -m fleet_ratchets.runtime_write_ratchet }
Invoke-Stage "windows-only ratchet"               { & $py -m fleet_ratchets.windows_only_ratchet }
Invoke-Stage "probe fake ratchet"                 { & $py -m fleet_ratchets.probe_fake_ratchet }
Invoke-Stage "glossary ratchet" { & $py -m fleet_ratchets.glossary_ratchet }
Invoke-Stage "personal data ratchet" { & $py -m fleet_ratchets.personal_data_ratchet }
Invoke-Stage "start here ratchet" { & $py -m fleet_ratchets.start_here_ratchet }
Invoke-Stage "security ratchet" { & $py -m fleet_ratchets.security_ratchet }
Invoke-Stage "port host ratchet" { & $py -m fleet_ratchets.port_host_ratchet }
Invoke-Stage "clean tree ratchet" { & $py -m fleet_ratchets.clean_tree_ratchet }
# Runtime write probe, first half: what already sits untracked or ignored under
# the code folders, so the probe after the tests names only what they wrote.
$runtimeSnapshot = Join-Path ([IO.Path]::GetTempPath()) "runtime-write-snapshot-$PID.json"
Invoke-Stage "runtime write probe (snapshot)" { & $py -m fleet_ratchets.runtime_write_ratchet --snapshot $runtimeSnapshot }
Invoke-Stage "pytest (unit, non-e2e)"             { & $py -m pytest --ignore=tests/e2e }

# e2e routing: run the browser slice the branch's diff vs main needs, not always
# the whole tests/e2e suite. Fail-safe: no classifier verdict, or CI, runs full.
$tier = "full"; $e2eTarget = "tests/e2e"; $e2eBrowsers = ""; $routeReason = ""
if ($env:CI -eq "true") {
    $routeReason = "CI always runs the full e2e suite"
} else {
    $classifyOut = & $py "scripts/classify_e2e.py"
    $kv = @{}
    foreach ($line in $classifyOut) {
        if ($line -match '^(E2E_[A-Z_]+)=(.*)$') { $kv[$matches[1]] = $matches[2] }
    }
    if ($kv.ContainsKey("E2E_TIER") -and $kv["E2E_TIER"]) {
        $tier = $kv["E2E_TIER"]
        $e2eTarget = $kv["E2E_PYTEST_TARGET"]
        $e2eBrowsers = $kv["E2E_BROWSERS"]
        $routeReason = $kv["E2E_REASON"]
    } else {
        $routeReason = "classifier gave no verdict -- defaulting to full (fail-safe)"
    }
}

if ($tier -eq "skip") {
    Write-Host ""
    Write-Host ">> e2e routing: SKIP browser suite (no e2e surface touched)" -ForegroundColor Cyan
    Write-Host "   reason: $routeReason" -ForegroundColor DarkGray
    Write-Host "[PASS] pytest (e2e) - skipped, diff touches no e2e surface" -ForegroundColor Green
} else {
    Write-Host ""
    Write-Host ">> e2e routing: $tier" -ForegroundColor Cyan
    Write-Host "   reason: $routeReason" -ForegroundColor DarkGray
    # A `surface` tier names several targets, space-separated: split them into
    # separate pytest args (one arg "a.py b.py" is a missing path).
    $e2eArgs = @($e2eTarget -split '\s+' | Where-Object { $_ })
    foreach ($b in ($e2eBrowsers -split ',' | Where-Object { $_ })) {
        $e2eArgs += @("--browser", $b)
    }
    $label = if ($e2eBrowsers) { $e2eBrowsers } else { "suite-default" }
    Invoke-Stage "pytest e2e (${tier}: $e2eTarget, $label)" { & $py -m pytest @e2eArgs }
}
Invoke-Stage "runtime write probe" { & $py -m fleet_ratchets.runtime_write_ratchet --probe $runtimeSnapshot }

Write-Host ""
Write-Host "[PASS] all checks green - safe to ship." -ForegroundColor Green
Complete-Gate 0
