"""OpenOutFind as a library: exclude, find and leads, in this process."""
from unittest.mock import patch

import pytest

import openoutfind
from openoutfind.core.errors import ErrorType, OpenOutFindError
from openoutfind.core.pipeline import brief
from tests.factories import exportable_deal


@pytest.fixture(autouse=True)
def _nothing_excluded():
    yield
    openoutfind.exclude([])


def _finds():
    """A cycle that produces one exportable lead per action."""
    def action(_config, buy_addresses=False, max_new_lookups=None):
        exportable_deal()
        return True
    return patch("openoutfind.core.cycle.run_one_action", side_effect=action)


@pytest.mark.django_db
def test_find_runs_the_job_to_its_goal_on_the_given_brief(site_config):
    with patch("openoutfind.core.readiness.check_ready"), _finds():
        result = openoutfind.find(2, brief="A fit is: a roaster.")

    assert result.reached and result.produced == 2  # noqa: PLR2004
    assert brief.stored().rules == "A fit is: a roaster."


@pytest.mark.django_db
def test_find_ends_when_the_caller_says_stop(site_config):
    with patch("openoutfind.core.readiness.check_ready"), _finds():
        result = openoutfind.find(5, should_stop=lambda: True)

    assert result.stopped_because == ErrorType.GOAL_UNREACHED
    assert result.produced == 0


@pytest.mark.django_db
def test_find_refuses_a_configuration_that_cannot_run():
    refusal = OpenOutFindError(ErrorType.BAD_CONFIG, "set OPENOUTFIND_AI_MODEL")
    with patch("openoutfind.core.readiness.check_ready", side_effect=refusal), \
            pytest.raises(OpenOutFindError):
        openoutfind.find(1)


@pytest.mark.django_db
@pytest.mark.parametrize("stop", ["unanchored", "buyer_unclear"])
def test_any_expected_stop_comes_back_as_a_result(site_config, stop):
    """A library host gets the JobResult, rows standing, not an exception mid-run."""
    from openoutfind.core.pipeline.walk import Unanchored

    refusal = (Unanchored() if stop == "unanchored"
               else OpenOutFindError(ErrorType.BUYER_UNCLEAR, "the texts do not say"))
    with patch("openoutfind.core.readiness.check_ready"), \
            patch("openoutfind.core.cycle.run_one_action", side_effect=refusal):
        result = openoutfind.find(1)

    assert result.stopped_because == stop
    assert result.produced == 0 and not result.reached


@pytest.mark.django_db
@pytest.mark.parametrize("blank", ["", "   \n\t "])
def test_a_blank_brief_is_refused_before_anything_runs(site_config, blank):
    """`check_ready` pings the model and writes the operator row; a blank brief must be
    refused before it, and must never replace a real one."""
    with patch("openoutfind.core.readiness.check_ready") as ready, \
            pytest.raises(OpenOutFindError) as exc:
        openoutfind.find(1, brief=blank)

    assert exc.value.error_type == ErrorType.BAD_CONFIG
    ready.assert_not_called()
    assert brief.stored() is None


@pytest.mark.django_db
def test_adopt_refuses_a_blank_brief(site_config):
    brief.adopt("A fit is: a roaster.")

    with pytest.raises(OpenOutFindError) as exc:
        brief.adopt("  ")

    assert exc.value.error_type == ErrorType.BAD_CONFIG
    assert brief.stored().rules == "A fit is: a roaster."


def test_the_exclude_list_is_read_from_any_thread():
    """A host may set the list in one thread and run `find` or `leads` in another; a
    contextvar would read empty there and deliver excluded people again."""
    import threading

    from openoutfind.core import exclude as excluded

    openoutfind.exclude(["https://www.linkedin.com/in/ada/"])
    seen = []
    worker = threading.Thread(
        target=lambda: seen.append(excluded.is_excluded("https://www.linkedin.com/in/ada")))
    worker.start()
    worker.join()

    assert seen == [True]


@pytest.mark.django_db
def test_leads_are_the_accepted_records_less_the_excluded():
    kept = exportable_deal()
    left_out = exportable_deal()

    openoutfind.exclude([left_out.lead.profile_url + "/"])
    urls = [row["linkedin_url"] for row in openoutfind.leads()]

    assert urls == [kept.lead.profile_url]
