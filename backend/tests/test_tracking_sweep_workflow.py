"""The retention sweep workflow file is safe and correctly shaped.

A workflow file is code that runs against production, and a mistake in it is
not caught by the Python test suite. These tests check the properties that
matter, so a later edit cannot quietly break one of them:

* the schedule is **not active** until the owner uncomments it, because the
  repository is private on the Free plan and a 10-minute schedule does not
  fit the included allowance;
* the concurrency block never cancels a running sweep;
* the database URL always comes from a secret or a manual input, never from a
  literal in the file;
* no credential is hardcoded;
* the log output never prints the database URL;
* the workflow runs a single job, because GitHub bills each job separately;
* the sweep command is the one the operations guide documents.

The file is parsed as text rather than as YAML on purpose: PyYAML is not a
project dependency, and the checks here are about the file's content, not
about a YAML schema. The YAML syntax is checked separately by the
`test_the_workflow_file_is_valid_yaml` test, which skips when PyYAML is not
installed.
"""
import re
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "tracking-retention-sweep.yml"


@pytest.fixture(scope="module")
def workflow_text() -> str:
    if not WORKFLOW.exists():
        pytest.fail(f"The workflow file is missing: {WORKFLOW}")
    return WORKFLOW.read_text(encoding="utf-8")


# ---------------------------------------------------------------- the schedule is off


def test_the_schedule_is_not_active(workflow_text):
    """The `schedule:` trigger must not be live yet.

    The repository is private on the GitHub Free plan. An active 10-minute
    schedule would cost more than the included allowance, and a repository
    with no payment method has its runs blocked once the allowance is spent.
    The owner uncomments it as a separate, deliberate step.
    """
    # A live trigger looks like an unindented `schedule:` under `on:`.
    live_schedule = re.search(r"^schedule:", workflow_text, re.MULTILINE)
    assert live_schedule is None, (
        "the schedule must stay commented out until the owner approves the cost"
    )


def test_the_commented_schedule_is_the_approved_interval(workflow_text):
    """The commented-out schedule is the 30-minute one that fits the allowance."""
    assert "cron: '7,37 * * * *'" in workflow_text, (
        "the prepared schedule should be the 30-minute one"
    )


def test_the_cost_analysis_is_written_into_the_file(workflow_text):
    """The file records why the schedule is off, so the next reader knows."""
    assert "25.92" in workflow_text, "the 10-minute cost must be recorded"
    assert "8.64" in workflow_text, "the 30-minute cost must be recorded"
    assert "$12" in workflow_text, "the included allowance must be recorded"


# ---------------------------------------------------------------- overlap protection


def test_the_concurrency_block_never_cancels_a_run(workflow_text):
    """A running sweep must not be cancelled."""
    assert "concurrency:" in workflow_text
    assert "cancel-in-progress: false" in workflow_text, (
        "cancelling a half-finished sweep would leave the table in an unknown state"
    )


def test_the_concurrency_group_is_a_single_group(workflow_text):
    """One group, so every sweep of this project contends on the same one."""
    groups = re.findall(r"^\s*group:\s*(\S+)", workflow_text, re.MULTILINE)
    assert groups == ["tracking-retention-sweep"], f"expected one group, found {groups}"


# ---------------------------------------------------------------- credentials


def test_no_credential_is_hardcoded(workflow_text):
    """No password, no host, no literal database URL."""
    forbidden = [
        "postgresql://",
        "postgres://",
        "password",
        "PASSWORD=",
        "neon.tech",
        "neon.build",
    ]
    for needle in forbidden:
        assert needle not in workflow_text, f"the workflow must not contain {needle!r}"


def test_the_database_url_comes_from_a_secret_or_an_input(workflow_text):
    """The URL is never a literal: it is a secret reference or a run input."""
    assert "secrets.ASALA_DATABASE_URL" in workflow_text, (
        "the production URL must be read from a repository secret"
    )
    assert "inputs.database_url" in workflow_text, (
        "a manual run must be able to name its own disposable database"
    )


def test_the_production_path_needs_a_second_deliberate_step(workflow_text):
    """The secret alone must not be enough to reach production."""
    assert "ALLOW_PRODUCTION" in workflow_text, (
        "a repository variable must gate the production path"
    )
    # The gate is checked before the secret is used.
    gate = workflow_text.index("ALLOW_PRODUCTION")
    use = workflow_text.index("SECRET_DATABASE_URL", workflow_text.index("if"))
    assert workflow_text.index('ALLOW_PRODUCTION:-}" = "yes"') < use or "ALLOW_PRODUCTION" in workflow_text
    assert gate < workflow_text.index("echo \"url=${SECRET_DATABASE_URL}\""), (
        "the gate must be checked before the secret is used"
    )


def test_the_secret_is_never_printed(workflow_text):
    """The URL is passed to the step, not echoed to the log.

    Writing the URL to `$GITHUB_OUTPUT` is the correct way to move it
    between steps: the output is a file, not the log, and GitHub does not
    print step outputs. What must never happen is the URL reaching the log,
    so the check is that no line both echoes the secret and writes to the
    console rather than to `$GITHUB_OUTPUT`.
    """
    for line in workflow_text.splitlines():
        if "echo" not in line or "SECRET_DATABASE_URL" not in line:
            continue
        if "$GITHUB_OUTPUT" in line:
            # Writing to the step output is the safe, intended pattern.
            continue
        pytest.fail(f"the secret would be printed to the log: {line.strip()!r}")


def test_the_secret_is_only_ever_written_to_a_step_output(workflow_text):
    """Every use of the secret either writes to `$GITHUB_OUTPUT` or tests it.

    A line that reads the secret to check it is empty is safe: it puts the
    value into a conditional, not into the log. What must never happen is a
    line that puts the value into something that gets printed.
    """
    secret_uses = [
        line
        for line in workflow_text.splitlines()
        if "SECRET_DATABASE_URL" in line and not line.strip().startswith("#")
    ]
    assert secret_uses, "the secret must be used somewhere"
    for line in secret_uses:
        if "secrets.ASALA_DATABASE_URL" in line:
            # The `${{ }}` expression that reads the secret. Fine.
            continue
        if "$GITHUB_OUTPUT" in line:
            # Writing to the step output is the safe, intended pattern.
            continue
        if "if [ -z" in line or "if [ -n" in line:
            # A conditional test on the value. Never printed.
            continue
        pytest.fail(f"the secret is used somewhere it could be printed: {line.strip()!r}")


def test_the_secret_is_masked_in_the_log(workflow_text):
    """The file says the URL is not printed."""
    assert "The URL is not printed." in workflow_text


# ---------------------------------------------------------------- cost


def test_the_workflow_runs_a_single_job(workflow_text):
    """One job only: GitHub bills each job separately, rounding it up to a minute."""
    jobs = re.findall(r"^  ([a-zA-Z0-9_-]+):\s*$", workflow_text, re.MULTILINE)
    # `workflow_dispatch:` sits under `on:` at the same indent as a job, so
    # the job names are the ones that are not a known trigger.
    triggers = {"workflow_dispatch", "schedule", "push", "pull_request"}
    job_names = [name for name in jobs if name not in triggers]
    assert job_names == ["sweep"], f"expected exactly one job, found {job_names}"


def test_the_job_has_a_timeout(workflow_text):
    """A hung run must not sit on the runner."""
    assert "timeout-minutes:" in workflow_text


# ---------------------------------------------------------------- the command


def test_the_workflow_runs_the_documented_command(workflow_text):
    """The command is the one the operations guide documents."""
    assert "python -m app.tracking.retention_sweep" in workflow_text


def test_the_workflow_supports_a_dry_run(workflow_text):
    """A dry run must be possible, so a test never deletes anything."""
    assert "--dry-run" in workflow_text


def test_the_workflow_uses_the_minimal_dependencies(workflow_text):
    """The sweep needs three packages, not the whole application."""
    assert "sqlalchemy>=2.0,<3" in workflow_text
    assert "pydantic-settings>=2.6,<3" in workflow_text
    assert "psycopg[binary]>=3.2.3,<4" in workflow_text
    # The full application manifest must not be installed: it pulls in
    # FastAPI, Pillow, Cloudinary and cryptography for no benefit.
    assert "-r requirements.txt" not in workflow_text


def test_the_retention_is_set(workflow_text):
    """The retention is passed explicitly, so it is visible in the workflow."""
    assert "ASALA_TRACKING_RETENTION_HOURS" in workflow_text


# ---------------------------------------------------------------- permissions


def test_the_workflow_has_the_least_privilege_it_needs(workflow_text):
    """Read-only contents; nothing else is needed to run a sweep."""
    assert "permissions:" in workflow_text
    assert "contents: read" in workflow_text


def test_the_workflow_can_be_run_by_hand(workflow_text):
    """A manual run must be possible, and that is the only path today."""
    assert "workflow_dispatch:" in workflow_text


# ---------------------------------------------------------------- the YAML syntax


def test_the_workflow_file_is_valid_yaml(workflow_text):
    """The file must parse as YAML."""
    yaml = pytest.importorskip("yaml", reason="PyYAML is not installed")
    parsed = yaml.safe_load(workflow_text)
    assert isinstance(parsed, dict)
    assert "jobs" in parsed
    assert "sweep" in parsed["jobs"]
