"""NSW optional-preferential (OPV) lower-house count.

NSW-only. Victorian count code (SRC/irv.py, SRC/preference_engine.py) is not
used or modified here.

Evidence: NSWEC SG2301 ballot-level preference files, aggregated per district
to (first-preference category, ordered distinct later categories, ballots) in
data/nsw/nsw2023_ballot_origin_sequences.csv.

State model.  In a category count every ballot sits with its highest-ranked
category still in the count, or is exhausted.  So for an origin O and alive
set S, the split of O's ballots across S + EXH is a fixed property of the
ballots, independent of exclusion order.  An exclusion of h (S = A + {h}) moves
each origin-O parcel held by h in proportion to

    (state(O, A)[X] - state(O, S)[X]) / state(O, S)[h],   X in A + {EXH}.

Both states are computed from the same ballots (districts where O, h and all
of A stood), so the differences are non-negative and earlier exhaustion is not
double counted (decision NSW-D3: exhaustion by first-preference party and
parties still in the count).

District evidence is shrunk towards pooled statewide evidence with
pseudo-count k (NSW_OPV_DISTRICT_SHRINKAGE_K, provisional; see NSW-OPEN-1).
"""
from __future__ import annotations

import csv
import math
from functools import lru_cache
from pathlib import Path

from SRC.constants import PARTIES

EXH = "EXH"
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SEQUENCES = ROOT / "data" / "nsw" / "nsw2023_ballot_origin_sequences.csv"
DEFAULT_SHRINKAGE_K = 5000.0


def district_key(name: str) -> str:
    return str(name).strip().upper()


class OnFinalPairPrior:
    """Prior for final ALP+ON / LNP+ON contests, blended into the ballot flows.

    Decision 8 Dec 2026 (NSW-OPEN-1 closed): because ON is inserted far above
    its 2023 level, the 2023 ballot flows are blended with priors rather than
    used alone.  The prior is the Victorian ON_SPECIAL_SCENARIO_PRIORS table
    (data/nsw/NSW_ON_FINAL_PAIR_PRIORS.csv, NSW seat types mapped to Victorian
    classes).  Those are compulsory-preference splits, so only the split of the
    non-exhausted share is blended; exhaustion stays from NSW ballot evidence.
    Keyed by parcel origin (Victoria keys by the excluded holder).
    """

    def __init__(self, path, seat_types: dict, weight: float):
        self.weight = max(0.0, min(1.0, float(weight)))
        self.seat_types = {district_key(k): v for k, v in seat_types.items()}
        self.table = {}
        with open(path, newline="") as fh:
            for r in csv.DictReader(fh):
                alive = frozenset(r["alive_set"].split("+"))
                vals = {p: float(r[p]) for p in ("ALP", "LNP", "ON") if r[p] not in ("", None)}
                self.table[(alive, r["origin"], r["seat_type"])] = vals

    def apply(self, district, origin, alive_after, flows):
        if self.weight <= 0:
            return flows, False
        prior = self.table.get((frozenset(alive_after), origin, self.seat_types.get(district_key(district))))
        if not prior:
            return flows, False
        alive = sorted(alive_after, key=PARTIES.index)
        exh = flows.get(EXH, 0.0)
        cont = sum(flows.get(x, 0.0) for x in alive)
        ptot = sum(prior.get(x, 0.0) for x in alive)
        psplit = {x: prior.get(x, 0.0) / ptot for x in alive} if ptot > 0 else None
        if psplit is None:
            return flows, False
        split = {x: flows.get(x, 0.0) / cont for x in alive} if cont > 0 else psplit
        out = {x: (1 - exh) * ((1 - self.weight) * split[x] + self.weight * psplit[x]) for x in alive}
        out[EXH] = exh
        return out, True


class BallotEvidence:
    """Origin/sequence ballot counts with exact state lookups."""

    def __init__(self, path=DEFAULT_SEQUENCES, shrinkage_k=DEFAULT_SHRINKAGE_K,
                 exclude_districts=(), prior: "OnFinalPairPrior | None" = None):
        self.prior = prior
        self.shrinkage_k = float(shrinkage_k)
        excluded = {district_key(d) for d in exclude_districts}
        # seqs[district][origin] = list[(tuple(later cats), ballots)]
        self.seqs: dict[str, dict[str, list]] = {}
        self.present: dict[str, frozenset] = {}
        with open(path, newline="") as fh:
            for row in csv.DictReader(fh):
                d = district_key(row["district"])
                if d in excluded:
                    continue
                seq = tuple(c for c in row["later_cat_sequence"].split(">") if c)
                self.seqs.setdefault(d, {}).setdefault(row["origin_cat"], []).append(
                    (seq, int(row["ballots"]))
                )
        for d, by_origin in self.seqs.items():
            cats = set(by_origin)
            for rows in by_origin.values():
                for seq, _ in rows:
                    cats.update(seq)
            self.present[d] = frozenset(cats)
        self._cache: dict = {}

    def districts_covering(self, cats) -> list[str]:
        need = frozenset(cats)
        return [d for d, p in self.present.items() if need <= p]

    def _counts(self, districts, origin, alive):
        """Counts of origin ballots by destination (alive cat or EXH)."""
        alive = frozenset(alive)
        out = {c: 0.0 for c in sorted(alive, key=PARTIES.index)}
        out[EXH] = 0.0
        n = 0.0
        for d in districts:
            for seq, b in self.seqs[d].get(origin, ()):
                n += b
                if origin in alive:
                    out[origin] += b
                    continue
                dest = next((c for c in seq if c in alive), EXH)
                out[dest] += b
        return n, out

    def state_pair(self, district, origin, alive_before, alive_after):
        """Shrunk (state_before, state_after) shares from common ballots."""
        key = (district_key(district) if district else None, origin,
               frozenset(alive_before), frozenset(alive_after))
        if key in self._cache:
            return self._cache[key]
        cover = set(alive_before) | {origin}
        pooled_ds = self.districts_covering(cover)
        nb_p, before_p = self._counts(pooled_ds, origin, alive_before)
        _, after_p = self._counts(pooled_ds, origin, alive_after)
        d = key[0]
        nb_d, before_d, after_d = 0.0, None, None
        if d in self.present and cover <= self.present[d]:
            nb_d, before_d = self._counts([d], origin, alive_before)
            _, after_d = self._counts([d], origin, alive_after)

        def share(counts_d, counts_p):
            dests = set(counts_p) | (set(counts_d) if counts_d else set())
            res = {}
            for x in sorted(dests, key=(*PARTIES, EXH).index):
                p = counts_p.get(x, 0.0) / nb_p if nb_p else 0.0
                if counts_d is not None and nb_d > 0:
                    w = nb_d / (nb_d + self.shrinkage_k)
                    res[x] = w * counts_d.get(x, 0.0) / nb_d + (1 - w) * p
                else:
                    res[x] = p
            return res

        result = (share(before_d, before_p), share(after_d, after_p), nb_p, nb_d)
        self._cache[key] = result
        return result

    def conditional_flow(self, district, origin, holder, alive_after):
        """Shares of an origin parcel held by `holder` moving to each of
        alive_after and EXH when `holder` is excluded."""
        alive_after = sorted(alive_after, key=PARTIES.index)
        alive_before = set(alive_after) | {holder}
        before, after, nb_p, nb_d = self.state_pair(
            district, origin, alive_before, alive_after
        )
        held = before.get(holder, 0.0)
        basis = "district+pooled" if nb_d else "pooled"
        if held > 1e-12:
            flows = {
                x: max(after.get(x, 0.0) - before.get(x, 0.0), 0.0) / held
                for x in alive_after + [EXH]
            }
        else:
            # No 2023 ballots of this origin reached the holder: use the
            # unconditional destination split for the new alive set.
            flows = {x: after.get(x, 0.0) for x in alive_after + [EXH]}
            basis += " (unconditional)"
        total = sum(flows.values())
        if total <= 0:
            flows = {x: 0.0 for x in alive_after}
            flows[EXH] = 1.0
            basis = "no evidence: exhausted"
        else:
            flows = {x: v / total for x, v in flows.items()}
        if self.prior is not None:
            flows, used = self.prior.apply(district, origin, alive_after, flows)
            if used:
                basis += f" + ON final-pair prior (w={self.prior.weight:g})"
        return flows, basis, nb_p, nb_d


def shock_flows(flows, origin, shocks):
    """Multiplicative log-normal tilt of one origin's conditional flows.

    `shocks` = {"sd": float, "z": {origin: {destination: z}}}, shared by every
    seat within a simulated election.  EXH is a destination, so exhaustion
    rates move with the same draw.  Returns renormalised shares.
    """
    if not shocks or not shocks.get("sd"):
        return flows
    z = shocks["z"].get(origin, {})
    vals = {x: v * math.exp(shocks["sd"] * z.get(x, 0.0)) for x, v in flows.items()}
    tot = sum(vals.values())
    return {x: v / tot for x, v in vals.items()} if tot > 0 else flows


def three_candidate_stage(standing, excluded):
    """Shares of continuing votes immediately before the last exclusion."""
    continuing = sum(votes for _, _, votes in standing)
    candidates = []
    for party, index, votes in sorted(standing, key=lambda item: -item[2]):
        entity = f"{party}-{index + 1}"
        candidates.append(dict(id=entity, entity=entity, category=party, party=party,
                               name="", share=100 * votes / continuing))
    gap = candidates[1]["share"] - candidates[2]["share"]
    return dict(candidates=candidates, excluded=excluded, gap=gap)


def run_count(district, district_votes, evidence: BallotEvidence,
              keep=None, trace=False, shocks=None):
    """Six-category OPV count.  `keep` forces a final pair (e.g. ALP, LNP).

    Shares are of votes still in the count at the final pair, as NSWEC
    reports the 2CP.  Returns exhaustion totals alongside.
    """
    votes0 = {p: float(district_votes.get(p, 0) or 0) for p in PARTIES}
    parcels = {h: {o: (votes0[h] if h == o else 0.0) for o in PARTIES} for h in PARTIES}
    exhausted = {o: 0.0 for o in PARTIES}
    alive = [p for p in PARTIES if votes0[p] > 0]
    if keep:
        for p in sorted(keep, key=PARTIES.index):
            if p not in alive:
                alive.append(p)
    totals = lambda: {h: sum(parcels[h].values()) for h in PARTIES}
    order, rows = [], []
    three = None
    while len(alive) > 2:
        t = totals()
        cands = [p for p in alive if not keep or p not in keep]
        if not cands:
            break
        h = min(cands, key=lambda p: (t[p], PARTIES.index(p)))
        if len(alive) == 3 and not keep and shocks is None:
            three = three_candidate_stage([(p, 0, t[p]) for p in alive], f"{h}-1")
        order.append(h)
        alive = [p for p in alive if p != h]
        moved = {x: 0.0 for x in alive + [EXH]}
        for o, amount in list(parcels[h].items()):
            if amount <= 0:
                continue
            flows, basis, nb_p, nb_d = evidence.conditional_flow(district, o, h, alive)
            flows = shock_flows(flows, o, shocks)
            for x, s in flows.items():
                if x == EXH:
                    exhausted[o] += amount * s
                else:
                    parcels[x][o] += amount * s
                moved[x] += amount * s
            if trace:
                rows.append(dict(excluded=h, origin=o, votes=amount, basis=basis,
                                 pooled_ballots=nb_p, district_ballots=nb_d, **flows))
            parcels[h][o] = 0.0
    t = totals()
    final = sorted(alive, key=lambda p: t[p], reverse=True)
    a, b = final[0], final[1]
    cont = t[a] + t[b]
    exh_total = sum(exhausted.values())
    formal = sum(votes0.values())
    out = {
        "winner": a, "runner_up": b,
        "winner_pct": t[a] / cont if cont else 0.0,
        "runner_up_pct": t[b] / cont if cont else 0.0,
        "margin": (t[a] / cont - 0.5) if cont else 0.0,
        "matchup": f"{a}-{b}",
        "elimination_order": ">".join(order),
        "final_votes": t,
        "exhausted": exh_total,
        "exhaust_rate": exh_total / formal if formal else 0.0,
        "exhausted_by_origin": exhausted,
    }
    out["three_candidate"] = three
    if trace:
        out["trace"] = rows
    return out


def run_district(district, district_votes, evidence: BallotEvidence, splits: dict | None = None):
    """Natural count plus forced ALP-LNP 2PP and ALP-ON 2CP.

    With `splits` for this district the natural count is candidate-split;
    the forced comparisons keep categories merged.
    """
    res = (run_count_split(district, district_votes, evidence, splits) if splits
           else run_count(district, district_votes, evidence))
    alp_lnp = run_count(district, district_votes, evidence, keep=("ALP", "LNP"))
    alp_on = run_count(district, district_votes, evidence, keep=("ALP", "ON"))
    pick = lambda r, p: r["winner_pct"] if r["winner"] == p else r["runner_up_pct"]
    res.update({
        "ALP_2PP": pick(alp_lnp, "ALP"), "LNP_2PP": pick(alp_lnp, "LNP"),
        "tpp_exhaust_rate": alp_lnp["exhaust_rate"],
        "ALP_ON_2CP": pick(alp_on, "ALP"), "ON_ALP_2CP": pick(alp_on, "ON"),
    })
    return res


# ---------------------------------------------------------------------------
# Split categories: more than one candidate in a category (LIB v NAT,
# several independents, several OTH candidates).  Six-category compression
# was the main 2023 replay error (Wagga Wagga, Port Macquarie, Barwon, ...).
# ---------------------------------------------------------------------------
DEFAULT_SIBLING_SHARE = {"LNP": 0.37, "IND": 0.21, "OTH": 0.178, "ALP": 0.37, "GRN": 0.37, "ON": 0.37}
# Share of an excluded candidate's ballots whose next preference is another
# candidate of the same category (pooled 2023 NSW ballots, lower-polling
# siblings: data/nsw/nsw2023_sibling_transfers.csv).  ALP/GRN/ON never had
# two candidates in 2023 and borrow the LNP value (placeholder).


def run_count_split(district, district_votes, evidence: BallotEvidence, splits: dict,
                    sibling_share: dict | None = None, trace=False, shocks=None):
    """Candidate-split OPV count.

    `splits` = {category: [share, share, ...]} (shares of that category's
    primary, summing to 1).  Each sub-candidate is a separate holder for
    exclusion order.  When a sub-candidate is excluded while a sibling is
    still in the count, a fraction `sibling_share[cat]` of each parcel goes to
    the siblings (by current vote) and the rest follows the category's
    conditional flow as if the category had been excluded.  Votes reaching a
    split category are shared among its live sub-candidates by current vote.
    """
    sib = dict(DEFAULT_SIBLING_SHARE, **(sibling_share or {}))
    votes0 = {p: float(district_votes.get(p, 0) or 0) for p in PARTIES}
    holders = []
    for p in PARTIES:
        if votes0[p] <= 0:
            continue
        shares = [s for s in splits.get(p, [1.0]) if s > 0] or [1.0]
        tot = sum(shares)
        for i, s in enumerate(shares):
            holders.append((p, i, votes0[p] * s / tot))
    parcels = {(p, i): {o: (v if o == p else 0.0) for o in PARTIES} for p, i, v in holders}
    alive = [(p, i) for p, i, _ in holders]
    exhausted = {o: 0.0 for o in PARTIES}
    total = lambda h: sum(parcels[h].values())
    order, rows = [], []
    three = None

    def give(cat, amount, origin, alive_h):
        hs = [h for h in alive_h if h[0] == cat]
        tv = sum(total(h) for h in hs)
        for h in hs:
            parcels[h][origin] += amount * (total(h) / tv if tv > 0 else 1 / len(hs))

    while len(alive) > 2:
        h = min(alive, key=lambda x: (total(x), PARTIES.index(x[0]), x[1]))
        if len(alive) == 3 and shocks is None:
            three = three_candidate_stage([(p, i, total((p, i))) for p, i in alive],
                                          f"{h[0]}-{h[1] + 1}")
        order.append(f"{h[0]}{'' if h[1] == 0 else h[1] + 1}")
        alive = [x for x in alive if x != h]
        cats_after = sorted({x[0] for x in alive}, key=PARTIES.index)
        siblings = [x for x in alive if x[0] == h[0]]
        for o, amount in list(parcels[h].items()):
            if amount <= 0:
                continue
            if siblings:
                to_sib = amount * sib.get(h[0], 0.0)
                give(h[0], to_sib, o, siblings)
                rest_cats = [c for c in cats_after if c != h[0]]
                rest = amount - to_sib
                if rest_cats:
                    flows, basis, *_ = evidence.conditional_flow(district, o, h[0], rest_cats)
                    flows = shock_flows(flows, o, shocks)
                else:
                    flows, basis = {EXH: 1.0}, "no other category"
            else:
                rest = amount
                flows, basis, *_ = evidence.conditional_flow(district, o, h[0], cats_after)
                flows = shock_flows(flows, o, shocks)
            for x, s in flows.items():
                if x == EXH:
                    exhausted[o] += rest * s
                else:
                    give(x, rest * s, o, alive)
            if trace:
                rows.append(dict(excluded=order[-1], origin=o, votes=amount, basis=basis,
                                 to_siblings=amount - rest, **flows))
            parcels[h][o] = 0.0
    final = sorted(alive, key=total, reverse=True)
    a, b = final[0], final[1]
    cont = total(a) + total(b)
    formal = sum(votes0.values())
    exh_total = sum(exhausted.values())
    cat_votes = {p: 0.0 for p in PARTIES}
    for x in alive:
        cat_votes[x[0]] += total(x)
    out = {
        "winner": a[0], "runner_up": b[0],
        "winner_pct": total(a) / cont if cont else 0.0,
        "runner_up_pct": total(b) / cont if cont else 0.0,
        "margin": (total(a) / cont - 0.5) if cont else 0.0,
        "matchup": f"{a[0]}-{b[0]}", "elimination_order": ">".join(order),
        "final_votes": cat_votes, "exhausted": exh_total,
        "exhaust_rate": exh_total / formal if formal else 0.0,
        "exhausted_by_origin": exhausted, "split": True,
    }
    out["three_candidate"] = three
    if trace:
        out["trace"] = rows
    return out
