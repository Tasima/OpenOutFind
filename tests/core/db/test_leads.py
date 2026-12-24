# tests/core/db/test_leads.py
"""What ``store_rows`` keeps of a discovery row beyond the text and the vector.

The employer's LinkedIn page is kept **on the lead**, not on the ``Company``: a company
with no domain is keyed on its name, so two different firms of one name share a row, and
a page kept there would hand some people the other firm's.
"""
import pytest

from openoutfind.core.db.leads import store_rows
from openoutfind.crm.models import Company, Lead

ACME_HARARE = "https://www.linkedin.com/company/acme-bakery-harare"
ACME_BULAWAYO = "https://www.linkedin.com/company/acme-bakery-bulawayo"


def _row(handle, **over):
    row = {
        "contact_linkedin_profile_url": f"https://www.linkedin.com/in/{handle}",
        "contact_full_name": handle.title(),
        "contact_headline": "Owner at Acme Bakery",
        "contact_job_title": "Owner",
        "company_name": "Acme Bakery",
    }
    row.update(over)
    return row


def _lead(handle):
    return Lead.objects.get(profile_url=f"https://www.linkedin.com/in/{handle}")


@pytest.mark.django_db
class TestTheEmployersLinkedInPage:
    def test_a_new_lead_keeps_the_page_its_row_reported(self):
        store_rows([_row("ada", company_linkedin_url=ACME_HARARE)])

        assert _lead("ada").company_linkedin_url == ACME_HARARE

    def test_two_firms_of_one_name_share_a_company_and_keep_their_own_pages(self):
        """Neither has a domain, so both are filed under ``name:acme bakery``."""
        store_rows([_row("ada", company_linkedin_url=ACME_HARARE),
                    _row("bob", company_linkedin_url=ACME_BULAWAYO)])

        assert Company.objects.count() == 1
        assert _lead("ada").company_linkedin_url == ACME_HARARE
        assert _lead("bob").company_linkedin_url == ACME_BULAWAYO

    def test_a_row_reporting_no_page_stores_null(self):
        store_rows([_row("ada"), _row("bob", company_linkedin_url="  ")])

        assert _lead("ada").company_linkedin_url is None
        assert _lead("bob").company_linkedin_url is None

    def test_a_placeholder_employer_stores_no_page(self):
        """"Self employed" names no company, and the page stapled to it is somebody else's."""
        store_rows([_row("ada", company_name="Self employed",
                         company_linkedin_url=ACME_HARARE)])

        assert _lead("ada").company is None
        assert _lead("ada").company_linkedin_url is None

    def test_a_person_already_stored_is_left_as_they_were(self):
        """A page that returns a known person is evidence about its search; it rewrites
        nothing about them, this field included."""
        store_rows([_row("ada")])
        store_rows([_row("ada", company_linkedin_url=ACME_HARARE)])

        assert _lead("ada").company_linkedin_url is None
