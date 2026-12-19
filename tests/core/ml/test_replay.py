# tests/core/ml/test_replay.py
"""The offline replay: a synthetic store where fits sit apart from no-fits, so a qualifier
that learns at all must find them faster than a random order does."""
import math

import numpy as np
import pytest

from openoutfind.core.ml import replay
from openoutfind.core.ml.qualifier import BayesianQualifier

DIM = 8


def _store(n=60, fits=15, seed=3):
    """Two clusters in an 8-dim space, fits around +1 and no-fits around −1, shuffled into
    a verdict order, plus three anchors near the fits."""
    rng = np.random.default_rng(seed)
    X = np.vstack([rng.normal(1.0, 0.4, (fits, DIM)), rng.normal(-1.0, 0.4, (n - fits, DIM))])
    y = np.array([1] * fits + [0] * (n - fits))
    order = rng.permutation(n)
    anchors = rng.normal(1.0, 0.4, (3, DIM))
    return X[order], y[order], anchors


def test_the_qualifier_finds_fits_faster_than_chance():
    X, y, anchors = _store()

    result = replay.run(X, y, anchors, warm=0, seeds=5, batch=2, sweep=(10,))

    random_at_20 = np.mean([c.at(20) for c in result["random"]])
    gp_at_20 = result["gp"][0].at(20)
    # Not every pick exploits: past three real fits the qualifier explores by BALD while
    # fits (anchors included) outnumber rejections, as a run does. Better than chance is
    # the claim, not a perfect score.
    assert gp_at_20 > random_at_20


def test_every_balance_cut_runs_and_judges_the_whole_pool():
    X, y, anchors = _store(n=30, fits=8)

    result = replay.run(X, y, anchors, warm=4, seeds=2, batch=3)

    assert [c.policy for c in result["gp"]] == [
        f"gp (balance until {k:g})" for k in replay.BALANCE_SWEEP]
    for curve in result["gp"]:
        assert len(curve.fits) == 26 and curve.fits[-1] == int(y[4:].sum())


def test_a_cut_is_a_subclass_not_an_edit():
    cls = replay.qualifier_class(20)

    assert issubclass(cls, BayesianQualifier) and cls._BALANCE_UNTIL_POSITIVES == 20
    assert BayesianQualifier._BALANCE_UNTIL_POSITIVES == 10
    assert replay.qualifier_class(math.inf)._BALANCE_UNTIL_POSITIVES == math.inf


def test_with_no_anchors_and_one_class_the_pick_is_random_until_it_can_fit():
    X, y, _ = _store(n=20, fits=5)

    curve = replay.replay_gp(X, y, anchors=None, warm=0, batch=2, budget=10)

    assert len(curve.fits) == 10


def test_the_table_reads_the_mean_of_random_and_each_cut():
    X, y, anchors = _store(n=30, fits=8)
    result = replay.run(X, y, anchors, seeds=2, batch=5, sweep=(0, 10))

    text = replay.table(result, checkpoints=(10, 25))

    assert "random (mean of 2)" in text and "gp (balance until 0)" in text
    assert "@10" in text and "@25" in text


@pytest.mark.django_db
def test_the_store_is_read_in_verdict_order(site_config):
    from openoutfind.crm.models import DealState, Outcome
    from tests.factories import DealFactory, LeadFactory

    def lead(value):
        return LeadFactory(embedding=np.full(384, value, dtype=np.float32).tobytes())

    DealFactory(lead=lead(1.0), state=DealState.QUALIFIED)
    DealFactory(lead=lead(2.0), state=DealState.FAILED, outcome=Outcome.WRONG_FIT)

    X, y, anchors = replay.load_store()

    assert y.tolist() == [1, 0] and X[:, 0].tolist() == [1.0, 2.0]
    assert anchors is None
