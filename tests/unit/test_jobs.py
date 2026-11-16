"""`jobs.submit_job` validates the job type in code (#123)."""

from __future__ import annotations

import pytest

from ytp.db import JOB_TYPES, Database
from ytp.jobs import submit_job


def test_a_type_that_is_not_in_the_code_list_is_refused_before_the_database(tmp_path):
    database = Database.open(tmp_path / "app.db")
    try:
        with pytest.raises(ValueError, match="unknown job type 'ftp'"):
            submit_job(database, "ftp", "some-id", "{}")
        assert database.query("SELECT COUNT(*) FROM jobs")[0][0] == 0
    finally:
        database.close()


def test_every_declared_type_is_accepted(tmp_path):
    database = Database.open(tmp_path / "app.db")
    try:
        for index, job_type in enumerate(JOB_TYPES):
            job, outcome = submit_job(database, job_type, f"id-{index}", "{}")
            assert outcome == "created"
            assert job.type == job_type
    finally:
        database.close()
