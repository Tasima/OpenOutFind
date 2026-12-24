# tests/core/test_contract.py
"""``openoutfind/contract/find.json`` — one example of everything ``find --json`` writes.

A program in another repository reads the installed copy and tests its own reader
against it, so the example has to be what the code writes. These tests hold it to
``export.lead_record``, ``find._write_run_object``, ``base.format_failure`` and
``status.next_action``: a key added to any of them fails here until the example has it.
"""
import json
from importlib import resources

import pytest

from openoutfind.core import export, status
from openoutfind.core.errors import ErrorType, OpenOutFindError
from openoutfind.core.job import Goal, JobResult
from openoutfind.core.management.base import format_failure
from openoutfind.core.management.commands.find import _write_run_object
from openoutfind.crm.models import Company, DealState
from tests.factories import DealFactory, LeadFactory

ERROR_TYPES = {value for name, value in vars(ErrorType).items()
               if name.isupper() and isinstance(value, str)}


@pytest.fixture(scope="module")
def contract():
    """The example as an installed package serves it."""
    text = resources.files("openoutfind").joinpath("contract", "find.json").read_text(
        encoding="utf-8")
    return json.loads(text)


def _is_run(line):
    return "goal" in line and "reached" in line


def _is_error(line):
    return set(line) == {"error"}


def _a_whole_lead_record():
    """A record with every field reported, through JSON as a reader gets it."""
    company = Company.objects.create(
        key="harbourroastery.example", name="Harbour Roastery",
        domain="harbourroastery.example", employees_min=11, employees_max=50)
    lead = LeadFactory(
        embedded=True, email="ada@harbourroastery.example", first_name="Ada",
        last_name="Moyo", full_name="Ada Moyo", job_title="Head of Roasting",
        company=company, profile_text="head of roasting at harbour roastery",
        source_fields={"contact_job_title": "Head of Roasting"},
        company_linkedin_url="https://www.linkedin.com/company/harbour-roastery")
    deal = DealFactory(lead=lead, state=DealState.RESOLVED, reason="roasts its own beans")
    return json.loads(json.dumps(export.lead_record(deal)))


class TestTheRecord:
    def test_it_holds_every_key_in_the_records_order(self, contract):
        assert list(contract["record"]) == list(export.JSON_FIELDS)

    @pytest.mark.django_db
    def test_each_value_is_the_kind_the_code_writes(self, contract):
        written = _a_whole_lead_record()

        kinds = {key: type(value).__name__ for key, value in contract["record"].items()}
        assert kinds == {key: type(value).__name__ for key, value in written.items()}


class TestTheRunObject:
    def test_its_keys_are_the_ones_find_writes(self, contract, capsys):
        result = JobResult(goal=Goal(10), produced_ids=list(range(10)))

        _write_run_object(result, {"type": "print_leads"}, 12, None)

        written = json.loads(capsys.readouterr().err)
        example = contract["stderr"]["goal_met"][0]
        assert list(example) == list(written)
        assert list(example["goal"]) == list(written["goal"])

    def test_its_next_action_is_shaped_as_status_writes_one(self, contract):
        written = status.next_action(
            {"complete": True}, {"balance": None},
            {"ranked_for_lookup": 0, "exportable": 12})

        example = contract["stderr"]["goal_met"][0]["next_action"]
        assert (example["type"], list(example)) == (written["type"], list(written))


class TestTheErrorObject:
    def test_its_keys_are_the_ones_a_failure_writes(self, contract):
        failure = OpenOutFindError(ErrorType.GOAL_UNREACHED, "stopped short")

        written = json.loads(format_failure(failure, as_json=True))

        example = contract["stderr"]["stopped_short"][-1]
        assert list(example) == list(written)
        assert list(example["error"]) == list(written["error"])

    def test_every_type_named_is_in_the_vocabulary(self, contract):
        lines = [line for case in contract["stderr"].values() for line in case]
        named = {line["error"]["type"] for line in lines if _is_error(line)}
        named |= {line["stopped_because"] for line in lines
                  if _is_run(line) and line["stopped_because"]}

        assert named and named <= ERROR_TYPES


class TestWhatStderrHolds:
    """The three shapes a reader has to tell apart, one JSON object to a line."""

    def test_a_met_goal_is_the_run_object_alone(self, contract):
        (run,) = contract["stderr"]["goal_met"]

        assert _is_run(run) and run["reached"] is True and run["stopped_because"] is None

    def test_a_short_run_is_the_run_object_and_then_its_error(self, contract):
        run, error = contract["stderr"]["stopped_short"]

        assert _is_run(run) and run["reached"] is False
        assert _is_error(error) and error["error"]["type"] == run["stopped_because"]

    def test_a_run_refused_before_any_work_is_the_error_alone(self, contract):
        (error,) = contract["stderr"]["refused"]

        assert _is_error(error)
