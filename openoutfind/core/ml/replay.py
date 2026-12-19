# openoutfind/core/ml/replay.py
"""An offline replay of the qualifier over a store's own verdicts.

Two questions the code states as open (CLAUDE.md, *The learning loop is an active
experiment*), answered on a labelled store without calling a model or a provider:

* **M2, the qualifier half — does the GP pick fits faster than chance?** Every labelled lead
  is put back in an unjudged pool; a policy picks which to "judge" next, and the store's
  verdict for that lead is revealed. ``gp`` picks as the run does — the qualifier's own
  acquisition axis (``acquisition_scores``: exploit by P(fit) in the cold phase and when
  rejections outnumber fits, else explore by BALD); ``random`` picks uniformly. The answer
  is the fits found after N verdicts.
* **M1 — where should balancing stop?** The same ``gp`` replay with
  ``BayesianQualifier._BALANCE_UNTIL_POSITIVES`` set to each K of a sweep, through a
  subclass, so the engine itself is not edited: 0 never balances, ``inf`` always does.

The pool is the store's labelled leads, in verdict order (``Lead.get_labeled_rows``): the
first ``warm`` verdicts are known to every policy from the start, as the store's own
history was, and the rest are the pool. The store's anchors stand in every ``gp`` replay,
as they do in a run. A replay judges only leads the store judged — the walk half of M2
(which pages get fetched) is not replayed.

Run it on a **copy** of a store — ``setup`` migrates whatever it opens::

    python -m openoutfind.core.ml.replay --db copy.sqlite3 [--warm 0] [--seeds 5] [--json]

It is slow on a large store: every ``batch`` picks refit the GP, O(n³) in the verdicts,
though a refit keeps the last searched kernel (``openoutlearn.qualifier.gpr_for``).
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from dataclasses import asdict, dataclass, field

import numpy as np

BALANCE_SWEEP = (0, 5, 10, 20, 30, math.inf)
CHECKPOINTS = (10, 25, 50, 100, 200, 400, 800)


@dataclass
class Curve:
    """One replay: which policy, and the fits found after each verdict."""

    policy: str
    fits: list[int] = field(default_factory=list)

    def at(self, n: int) -> int | None:
        """Fits found after ``n`` verdicts, or ``None`` past the end of the pool."""
        return self.fits[n - 1] if 0 < n <= len(self.fits) else None


def qualifier_class(balance_until: float):
    """``BayesianQualifier`` with balancing stopped at ``balance_until`` real fits."""
    from openoutfind.core.ml.qualifier import BayesianQualifier

    if balance_until == BayesianQualifier._BALANCE_UNTIL_POSITIVES:
        return BayesianQualifier
    return type(f"BalanceUntil{balance_until}", (BayesianQualifier,),
                {"_BALANCE_UNTIL_POSITIVES": balance_until})


def replay_random(y: np.ndarray, warm: int, seed: int) -> Curve:
    """Fits found when the pool is judged in a uniformly random order."""
    pool = np.asarray(y[warm:], dtype=int)
    order = np.random.default_rng(seed).permutation(len(pool))
    return Curve(policy=f"random (seed {seed})", fits=np.cumsum(pool[order]).tolist())


def replay_gp(X: np.ndarray, y: np.ndarray, anchors: np.ndarray | None, warm: int,
              balance_until: float = 10, batch: int = 1, seed: int = 0,
              budget: int | None = None) -> Curve:
    """Fits found when the qualifier picks, ``batch`` leads per refit.

    Before the GP can fit (one class only and no anchors) the pick is random, as nothing
    else could choose; the run would be firing searches then, not judging.
    """
    rng = np.random.default_rng(seed)
    qualifier = qualifier_class(balance_until)(seed=42, embedding_dim=X.shape[1],
                                               n_mc_samples=100)
    if warm:
        qualifier.warm_start(X[:warm], y[:warm])
    if anchors is not None and len(anchors):
        qualifier.set_anchors(anchors)

    pool = list(range(warm, len(y)))
    limit = len(pool) if budget is None else min(budget, len(pool))
    fits, found = [], 0
    while pool and len(fits) < limit:
        scored = qualifier.acquisition_scores(X[pool])
        if scored is None:
            picks = list(rng.choice(len(pool), size=min(batch, len(pool)), replace=False))
        else:
            _, scores = scored
            picks = list(np.argsort(-np.asarray(scores), kind="stable")[:batch])
        for index in sorted(picks, reverse=True):
            lead = pool.pop(index)
            qualifier.update(X[lead], int(y[lead]))
            found += int(y[lead])
            fits.append(found)
            if len(fits) >= limit:
                break
    return Curve(policy=f"gp (balance until {balance_until:g})", fits=fits)


def run(X: np.ndarray, y: np.ndarray, anchors: np.ndarray | None, warm: int = 0,
        seeds: int = 5, batch: int = 1, sweep=BALANCE_SWEEP,
        budget: int | None = None) -> dict:
    """Every replay the report needs: ``random`` over ``seeds`` seeds and ``gp`` at each K."""
    random_curves = [replay_random(y, warm, seed) for seed in range(seeds)]
    gp_curves = [replay_gp(X, y, anchors, warm, balance_until=k, batch=batch,
                           budget=budget) for k in sweep]
    return {"pool": int(len(y) - warm), "pool_fits": int(np.sum(y[warm:])),
            "warm": warm, "random": random_curves, "gp": gp_curves}


def table(result: dict, checkpoints=CHECKPOINTS) -> str:
    """The replays as one table: fits found after N verdicts, random as a mean."""
    marks = [n for n in checkpoints if n <= result["pool"]] or [result["pool"]]
    header = f"{'policy':<28}" + "".join(f"{f'@{n}':>8}" for n in marks)
    lines = [f"pool: {result['pool']} lead(s), {result['pool_fits']} fit(s); "
             f"{result['warm']} verdict(s) known from the start", "", header]
    if result["random"]:
        means = [np.mean([c.at(n) for c in result["random"]]) for n in marks]
        lines.append(f"{f'random (mean of {len(result['random'])})':<28}"
                     + "".join(f"{m:>8.1f}" for m in means))
    for curve in result["gp"]:
        lines.append(f"{curve.policy:<28}" + "".join(
            f"{'' if curve.at(n) is None else curve.at(n):>8}" for n in marks))
    return "\n".join(lines)


def load_store():
    """``(X, y, anchors)`` from the configured store, in verdict order."""
    from openoutfind.core.pipeline.icp import stored_anchors
    from openoutfind.crm.models import Lead

    _, X, y = Lead.get_labeled_rows()
    return X.astype(np.float64), y.astype(int), stored_anchors()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m openoutfind.core.ml.replay",
                                     description=__doc__.split("\n\n")[0])
    parser.add_argument("--db", required=True, help="the store to replay (use a copy)")
    parser.add_argument("--warm", type=int, default=0,
                        help="earliest verdicts known from the start (default 0)")
    parser.add_argument("--seeds", type=int, default=5, help="random orders averaged")
    parser.add_argument("--batch", type=int, default=1, help="picks per GP refit")
    parser.add_argument("--budget", type=int, default=None,
                        help="stop each GP replay after this many verdicts")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    import openoutfind

    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    openoutfind.setup(db=args.db)
    X, y, anchors = load_store()
    if len(y) <= args.warm:
        print(f"the store holds {len(y)} verdict(s): nothing to replay", file=sys.stderr)
        return 1

    result = run(X, y, anchors, warm=args.warm, seeds=args.seeds, batch=args.batch,
                 budget=args.budget)
    if args.as_json:
        print(json.dumps({**result, "random": [asdict(c) for c in result["random"]],
                          "gp": [asdict(c) for c in result["gp"]]}))
    else:
        print(table(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
