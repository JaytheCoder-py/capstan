# DECISIONS

Every choice the published spec fails to make, recorded here: ambiguity,
choice, citation, and the pinning test that locks it in. Every entry names
a test that exists and fails under the reading it rejects; none is left
pending, and `tests/test_readme_claims.py` fails if one ever is.

## 1. Tie-breaking in group selection and "n-th largest"

**Ambiguity:** the capping guide's ranking language ("largest", "second
largest", ...) does not specify what happens when two companies have equal
weight.

**Choice:** rank by weight descending; ties broken by stable input order
(the order names first appear in the input mapping).

**Citation:** CapEngine build plan, 2026-08-16, "DECISIONS.md seed entries" §1.

**Pinning tests:**
`tests/test_three_level.py::test_ranking_ties_are_broken_by_input_order` —
two companies at exactly 10%; whichever appears first in the mapping is
the largest company and keeps 10%, while the other becomes the second
largest and is capped to 9%. Feeding the same two names in the opposite
order swaps the outcome, so the test fails under any tie-break that is
not input order (including sorting by name).
`tests/test_two_level.py::test_the_largest_company_is_chosen_by_input_order_when_weights_tie`
— the same swap for rule 4.3's single x-allowance.
`tests/test_single_level.py::test_trace_names_co_capped_companies_heaviest_first`
pins the descending-weight half of the rule.

## 2. `>` vs `≥` at the cap boundary

**Ambiguity:** the Capping Methodology guide v5.2 and its companion
overview document disagree on the breach comparison at the boundary; the
overview document uses `>=`.

**Choice:** strict `>` (plus the `EPS` guard), per guide v5.2.

**Citation:** CapEngine build plan, 2026-08-16, "DECISIONS.md seed entries"
§2; FTSE Russell Capping Methodology guide v5.2 (June 2026).

**Pinning test:**
`tests/test_single_level.py::test_weight_exactly_at_the_cap_is_not_a_breach` —
two names at exactly 50% under a 50% cap come back untouched. Under the
overview document's `>=` reading both would be capped, which also leaves
the redistribution step with no uncapped names to spread the excess over.

## 3. Termination guard

**Ambiguity:** the spec defines no numeric tolerance or iteration cap for
the "repeated until no company weight exceeds y%" language.

**Choice:** `EPS = 1e-12` breach tolerance and `MAX_ITERATIONS = 100`,
defined once in `schemes.py` and imported everywhere.

**Citation:** CapEngine build plan, 2026-08-16, "DECISIONS.md seed entries"
§3.

**Pinning tests:** three, one per half of the decision.
`tests/test_single_level.py::test_overshoot_smaller_than_eps_is_not_a_breach`
pins the tolerance — a weight over the cap by 5e-13 must not start a
capping round.
`tests/test_single_level.py::test_refusing_to_iterate_past_the_guard`
pins the bound — with `MAX_ITERATIONS` monkeypatched to 1, a case needing
two rounds raises `ConvergenceError` instead of returning weights that
still breach.
`tests/test_single_level_properties.py::test_capping_converges_well_inside_the_iteration_guard`
pins that the bound holds over generated vectors.

**Precedent for the bound (checked 2026-08-17):** the figure is not
arbitrary after all. FTSE Global Factor Index Series Ground Rules v8.8 (July
2026), section 6.6.2 "Relaxation of exposure and turnover targets", bounds
its own solver at exactly this number: "If after 100 iterations any of
equations (27), (28) and (29) are not satisfied, all targeted active
exposures are reduced by 2.5% and the whole process is attempted again."

Two caveats on how much that supports. It bounds a tilt/turnover solver, not
a capping redistribution — the same document's genuine capping-style loops
are unbounded ("by iterating ... to convergence", 6.5). And the Capping
Methodology guide itself has no iteration bound anywhere: every loop in it
terminates on a predicate ("This process is repeated until no company weight
exceeds y%", "(E.3) is repeated until all company weights are no greater
than y%"). So 100 is FTSE's own order of magnitude for "give up and relax",
but the decision to bound a *capping* loop at it remains ours.

**Measured headroom (2026-08-17, single-level engine):** 20,000 random
vectors of 3–200 names with uniform masses and feasible caps peaked at **6**
rounds. Adversarial input is much closer to the bound: geometrically decaying
masses (ratio 0.5) at the tightest feasible cap (`1/n`) took **37** rounds at
n=200 and **76** at n=500, and *exceeded* 100 at n=1000, where the engine
raises `ConvergenceError`. The bound is therefore correct for review-sized
universes but is not a safe upper bound for a Russell-scale universe at a cap
near `1/n`. Revisit when an engine is pointed at a full index — see the Task 3
report.

**Measured headroom (2026-08-17, rule 4.2 engine):** 32,000 vectors of 15 to
45 companies across the eight aggregate variants peaked at **22** rounds in
total across step 1, step 3 and the E.3 loop. The E.3 loop is separately
bounded by construction — each round pins at least one more top-group
company at y% and never unpins one — so it cannot exceed the group size.

## 4. Rule 4.3 redistribution basis

**Ambiguity:** the two-level rule (4.3) specifies that excess weight from
capped companies is redistributed across uncapped companies, but does not
state the redistribution basis.

**Choice:** pro-rata by weight, documented here as an inference (not
stated explicitly in the guide).

**Citation:** CapEngine build plan, 2026-08-16, "DECISIONS.md seed entries"
§4; guide v5.2 rule 4.3 ("The excess weight generated from Steps 1 & 2 is
distributed across uncapped companies of the index"), which names the
recipients but not the basis.

**Pinning test:**
`tests/test_two_level.py::test_redistribution_is_pro_rata_and_not_an_equal_split`
— input A 0.40, B 0.20, C 0.14, D 0.10, E 0.09, F 0.07 at 30/18. Pro-rata
lifts the free companies by 1.3, which carries C to 0.182 and forces a
second round; an equal split hands each of them 0.03, leaves C on 0.17,
and stops after one. The final vectors differ by 0.01 of index weight and
by a whole round.

The case has to have *unequal* free companies. Where they are equal the
two bases agree, and the two worked cases that look like they discriminate
do not: seeding an equal split leaves both
`::test_largest_company_takes_x_and_the_rest_take_y` and
`::test_redistribution_cascades_onto_a_third_company` passing, the latter
because C is pinned at y in the second round either way and the equal
D/E/F then absorb the same remainder. An earlier version of this entry
claimed the cascade case as the discriminator; it was wrong, and the
worked case above was added to replace it.

Two further tests do catch an equal split, and did so before this entry
was corrected:
`tests/test_two_level.py::test_trace_records_one_line_per_round_naming_each_level_applied`
asserts `redistributed 0.028` for case C's second round, where an equal
split moves 0.01, and
`tests/test_two_level_properties.py::test_capped_weights_satisfy_every_postcondition`
asserts `proportions_preserved` over generated vectors, which fails for any
redistribution that is not a common multiplier.

## 5. UCITS aggregate cap value

**Ambiguity:** the companion overview document self-contradicts, giving
48% for the UCITS aggregate cap in one table.

**Choice:** 38%, per guide v5.2 (the primary spec document).

**Citation:** CapEngine build plan, 2026-08-16, "DECISIONS.md seed entries"
§5; FTSE Russell Capping Methodology guide v5.2 (June 2026).

**Pinning test:**
`tests/test_regulatory.py::test_the_registry_carries_the_published_parameters_for_every_variant`
— asserts 38% for UCITS alongside the other eight variants' parameters, so
the overview document's 48% cannot be substituted without a failure.

## 6. Engine input granularity

**Ambiguity:** real-world index constituents may have multiple share
lines (e.g. multiple share classes) per company, but the capping rules are
expressed in terms of company-level weights.

**Choice:** capping engines take company-level weight vectors as input;
`lines.py` combines share lines into company weights before capping (guide
§3.2.1).

**Citation:** CapEngine build plan, 2026-08-16, "DECISIONS.md seed entries"
§6.

**Pinning tests:**
`tests/test_lines.py::test_lines_of_the_same_company_are_summed` — a
dual-line company reaches the engine as one 8.0-point constituent rather
than as two under 5%, which is the difference the rule is about.
`tests/test_lines.py::test_the_company_keeps_the_position_of_its_first_line`
pins the ordering the choice has to preserve: `_engine.rank_by_weight`
breaks ties on input order (entry 1), so a combiner that reordered the
vector would move which company counts as "the largest".
`tests/test_lines.py::test_a_line_mapped_onto_another_line_still_present_is_rejected`
pins the boundary of the choice — combination is a flat line-to-company
relation, not a chain the engines resolve.

## 7. Which company is "the largest" in rule 4.3

**Ambiguity:** rule 4.3 caps "the largest company" at x% and every
remaining company at y%, and repeats "until the largest company does not
exceed x% and all other remaining company's weights do not exceed y%". It
never says whether the largest company is re-elected at the top of each
round or fixed at the outset.

**Choice:** fixed once, from the input weights, by the entry-1 ranking.

**Reasoning:** the x allowance is the *looser* level, so re-electing each
round lets it chase whichever company the previous round's redistribution
happened to lift. The two readings are not academic — they disagree on 46%
of 20,000 generated vectors, by up to 0.34 of index weight — and only the
fixed reading satisfies the rule's own termination condition. Worked case:
A 0.40, B 0.40, C 0.16, D 0.02, E 0.01, F 0.01 at 30/18. Round 1 pins A at
0.30 and B at 0.18 and the freed 0.32 lifts C to 0.416, past the company
sitting on x. Re-electing hands C the x allowance in round 2 and stops at
A 0.30, B 0.18, **C 0.30**, D 0.11, E 0.055, F 0.055 — two companies above
y, so "all other remaining company's weights do not exceed y%" is still
false. Fixing the identity also matches rule 4.2.1's plain-language
statement of the same scheme: "If the largest company in the index has a
weight greater than 30%, it will be capped at 30%. Any remaining companies
in the index that have a weight greater than 18% will be capped at 18%."

**Citation:** guide v5.2 rules 4.3 and 4.2.1 (UCITS 30/18).

**Pinning tests:**
`tests/test_two_level.py::test_the_x_allowance_stays_with_the_company_that_was_largest_on_input`
— the worked case above; it asserts C finishes at 0.18 and that A is the
only company left above y.
`tests/test_two_level_properties.py::test_capping_is_idempotent` and
`::test_capped_weights_satisfy_every_postcondition` also fail under the
re-electing reading. Verified by seeding it: four tests catch it, and an
earlier, subtly wrong seeding of the same defect caught none, which is why
the worked case above is written out rather than left to the properties.

## 8. Rank positions in the rule 4.5 ladder

**Ambiguity:** stage 2 caps "the second largest company" at 9%, "the third
largest" at 8%, and so on. Capping the second largest can leave it below
the third largest, so by the time stage 2c runs, "the third largest
company" may name a company stage 2b has just capped. The guide does not
say when the ranking is read, nor whether a rank that has been settled can
be lifted again by a later sub-stage's redistribution.

**Choice:** the ranking is read once, at the top of each pass of stage 2,
and a rank position takes no further redistribution once its sub-stage has
settled it — whether or not the cap at that position actually bit.

**Reasoning:** the ladder is a top-down schedule of decreasing weights, and
either alternative destroys it. Re-reading the ranking after each
sub-stage makes 2c re-cap the company 2b just capped, leaving the real
third largest untouched above 9%. Letting a settled position keep
receiving redistribution undoes the sub-stage that just ran: in
`test_the_ladder_advances_when_a_company_is_lifted_over_the_cap`'s vector
the largest company sits at exactly 10%, so stage 2a caps nothing, and one
later redistribution would carry it to 10.125% — past the individual cap
the whole rule exists to enforce. The guide's own summary of the intended
shape is stage 2a's "Thus only one company will have a 10% weight in the
index".

**Citation:** guide v5.2 rule 4.5, stages 2a–2f.

**Pinning tests**, one per half, each verified by seeding the alternative:

*Ranking read once.* Seeding a re-read at every sub-stage is caught by 7
tests, of which the sharpest is
`tests/test_three_level.py::test_the_ladder_advances_when_a_company_is_lifted_over_the_cap`
— under the re-reading, 2c re-caps the company 2b has just settled and the
real third largest is never touched.

*Settled positions stop receiving.* Seeding "pin only when the cap
actually bit" is caught by 13 tests, including
`tests/test_three_level.py::test_only_one_company_keeps_a_ten_percent_weight`
and `::test_the_ladder_advances_even_when_a_rank_was_not_capped` — the
guide's own documented edge case, where B sits exactly on 9%, is not
capped, and must still be left there when 2c redistributes.

## 9. Whether sub-stage 2f iterates

**Ambiguity:** stage 1 ends "This process is repeated until no constituent
weight exceeds 10%", and so does rule 4.4. Sub-stage 2f carries no such
sentence: it caps "the sixth largest company and any lower ranking
companies" over 4% and then "The process then moves to Stage 3."

**Choice:** 2f is a single sweep. The repetition is stage 3's job.

**Reasoning:** every stage in the guide that iterates says so in as many
words, and 2f pointedly does not. It is also the only reading under which
stage 3 can ever fire: after a pass whose tail has been driven to 4% and
held there, the companies over 5% are a subset of the top five, which the
ladder caps at 10+9+8+7+6 = 40% — never *greater than* 40%, so the stage 3
test would be dead code. Under the single-sweep reading, 2f's own
redistribution can lift an unsettled company back over 5%, which is
exactly what stage 3 catches.

**Citation:** guide v5.2 rule 4.5, stages 1, 2f and 3.

**Pinning test:**
`tests/test_three_level.py::test_stage_three_repeats_stage_two_when_the_aggregate_still_breaches`
— 2f caps ten companies from 5.5% to 4% and the freed 0.15 lifts U1 from
1.4% to 5.6%, so the aggregate is still 45.6% and stage 2 runs again. Were
2f iterative, U1 would have been capped inside the first pass and stage 3
would never have fired.

## 10. What stage 3 re-tests

**Ambiguity:** stage 3 says "the weights of each company are checked", and
then names only the aggregate condition. The individual 10% cap is stage
1's business and is never re-tested by the published procedure.

**Choice:** the procedure repeats while *either* published constraint is
unmet — the aggregate condition or the 10% individual cap — and the same
pair is tested at the stage 2b–2e checks.

**Reasoning:** these indices are published as "No company is greater than
10%, and all companies that have a weight greater than 5% in aggregate are
no more than 40% of the index" (guide rule 4.7.4, and the same sentence
for every index in that table). A stage 2 redistribution can satisfy the
aggregate condition while lifting an unsettled company past 10%, and
stopping there would publish a breach of the index's own headline
threshold. Testing the aggregate alone is the guide's wording; testing
both is what the guide's own daily-monitoring rule requires of the result.

**Citation:** guide v5.2 rules 4.5 stage 3 and 4.7.4.

**Pinning tests:**
`tests/test_three_level.py::test_stage_two_is_repeated_when_only_the_individual_cap_is_breached`
— stage 3 finds the aggregate at 38.8%, inside the limit, while R1 sits at
11.3%; on the guide's wording the procedure would stop there.
`tests/test_three_level.py::test_the_ladder_advances_when_a_company_is_lifted_over_the_cap`
pins the same test at a stage 2b check.
`tests/test_three_level_properties.py::test_capped_weights_satisfy_every_postcondition`
asserts both constraints over generated vectors.

## 11. Stage 2 of rule 4.5 is not gated on the aggregate condition

**Ambiguity:** none in the guide, but the natural expectation — and the
build plan's transcription of the rule — is that stage 2 runs only "while
the 40% condition is breached". The guide's text does not gate it: stage 1
is followed by stage 2a and 2b unconditionally, and the first aggregate
test appears *after* 2b ("Following this procedure, if the total index
weight ... is NOT greater than 40% then no further capping is required").

**Choice:** follow the guide. Stage 2a and 2b always run, so the second
largest company is capped to 9% even in an index that already satisfies
the aggregate condition.

**Reasoning:** the guide gates other stages explicitly when it means to —
rule 4.2's Step 1 ends "If the weights after the y% capping satisfies the
capping target ... they then become the final weights of the index.
Otherwise, the capping proceeds to the next step" — and rule 4.5 has no
such sentence. Stage 2a's "Thus only one company will have a 10% weight in
the index" reads as a property of every index capped under this rule, not
of breached ones only.

**Citation:** guide v5.2 rule 4.5 stages 2a and 2b, against rule 4.2 Step 1.

**Pinning test:**
`tests/test_three_level.py::test_only_one_company_keeps_a_ten_percent_weight`
— two companies enter at exactly 10% and the companies over 5% total 35%,
inside the limit; 2b still caps the second to 9%. Under the gated reading
the vector would come back untouched.

## 12. Rule 4.5's output need not be a fixpoint of rule 4.5

**Ambiguity:** none — this entry records a *consequence* of §8 and §10 that
is surprising enough to be mistaken for a defect and "fixed" into
guide-divergence later.

**The behaviour:** capping an index under rule 4.5 and then capping the
result again can move weight. Worked case (24 companies): A, B, C at 0.10,
D at 0.0895, twenty names at 0.030525.

* 2a pins A at 10%. 2b caps B to 9%, freeing 0.01 over a free mass of
  0.80 — a lift of 1.0125 that takes C to 0.10125 and D to 0.09061875.
* C is over the 10% cap, so the ladder advances. 2c caps C to 8%, freeing
  0.02125 over a free mass of 0.70875, a lift of 0.73/0.70875 that takes
  **D to 0.09333571**.
* Nothing is over 10% and the companies over 5% total 0.363336, so the
  pass exits — leaving D, which is now the *second largest* company, above
  the 9% the ladder gives that position. D was at rank 4 when the ranking
  was read, and ranks are read once per pass (§8).

Re-running caps D at 9%, whose redistribution lifts the next company just
over 9% in turn: the second largest goes 0.093336 → 0.090372 → 0.090041 →
0.090005 → … Convergence is asymptotic, though it does terminate in float:
a median of 10 further re-runs reaches a bit-for-bit fixpoint, and none of
168 measured cases needed more than 11.

**Choice:** leave the engine alone and document it. Guide fidelity is the
stronger constraint; the alternative is to keep re-running until stable,
which no stage of rule 4.5 asks for and which would silently cap companies
the published procedure leaves alone. Every intermediate vector in that
chain already satisfies both published constraints, so there is nothing
wrong with the one the guide's procedure returns — it is simply not the
same vector as the limit of re-applying it.

**Consequence for callers:** cap once and publish the result. Do not loop
to stability. `cap_three_level`'s docstring carries the warning.

**Frequency:** 3 of 3,803 vectors from the property suite's strategy, and
168 of 3,299 drawn from the shape that provokes it, with a worst drift of
3.8e-3 of index weight.

**Citation:** guide v5.2 rule 4.5 stages 2a-2f and 3, which define the exit
condition in terms of the aggregate only and never in terms of the
procedure's own stability.

**Pinning tests:**
`tests/test_three_level.py::test_the_result_need_not_be_a_fixpoint_of_the_procedure`
— the worked case above, asserting that the second run moves weight, that
D lands on 9%, and that both runs are compliant. It fails if anyone makes
the engine loop to stability.
`tests/test_three_level_properties.py::test_re_running_preserves_both_published_constraints`
replaces the idempotence property rules 4.3 and 4.4 carry, and takes the
worked case as an `@example` because the strategy only wanders into that
region about once in a thousand draws. An idempotence assertion stood here
until review: it was false, and passed only because the strategy so rarely
reached the region.

## 13. Capping factor convention for MSCI 10/40

**Ambiguity:** none in MSCI's text, but it contradicts the convention the
FTSE engines use, so the difference has to be recorded rather than
smoothed over. `invariants.factors_valid` asserts `c ∈ (0, 1]`, which is
the FTSE reading — a capping factor scales a constituent's mass *down*.
That is false here.

**Choice:** MSCI capping factors are `final / original`, may exceed 1, and
are checked with `invariants.factors_positive`, not `factors_valid`.

**Reasoning:** the MSCI procedure does not cap companies down; it *forces*
chosen group entities onto ICL or CT from whichever side they start, and
the appendix's own worked example lifts entity 2 from 8.7% to 9.0%. A
factor above 1 is therefore the published outcome, not invented weight.
Appendix III gives the formula directly — `Factor(s,r) = AW(GE, r) / Σ uw`,
"the assigned weight (fixed) to the Group Entity ... over the uncapped
opening weight" — and its renormalisation `cw = uw × Factor / Σ(uw ×
Factor)` has a denominator of `Σ final = 1`, so no renormalisation pulls
the factor back under 1 the way it does for FTSE's E.13.

What still holds, and is what the property suite asserts instead: every
factor is positive and finite, and the factors reproduce the capped
weights under Appendix III's renormalisation. `invariants.factors_positive`
and `invariants.factors_reproduce_weights` were added for this; the second
is convention-neutral and holds for the FTSE engines too.

**Citation:** MSCI 10/40 Indexes Methodology (August 2021), Appendix III;
FTSE Russell Capping Methodology guide v5.2, Appendix B (E.13).

**Pinning tests:**
`tests/test_msci_10_40.py::test_factors_are_final_over_original_and_may_exceed_one`
— asserts entity 2's factor is `0.09/0.087 > 1`, which `factors_valid`
would reject.
`tests/test_msci_10_40.py::test_factors_reproduce_the_capped_weights` and
`tests/test_msci_10_40_properties.py::test_capped_weights_satisfy_every_postcondition`
pin the guarantee that replaces it.

## 14. Appendix II's worked example is an iteration, not the answer

**Ambiguity:** MSCI publishes one fully worked 21-entity example and never
says whether the pivots it uses are the ones its own algorithm would
choose for that input. The appendix is titled "Calculations description
for **each iteration**", and section 3.2.4 has every candidate "compared
to the preceding best iteration".

**Choice:** treat the figures as *one iteration* — the calculation for a
given pivot combination — and expose that calculation as `cap_at_pivots`.
The golden fixture is pinned through it. `cap_msci_10_40` runs the search
of section 3.2 and is free to return a different, better solution.

**Reasoning:** it is not the winner, and pretending otherwise would mean
breaking the search to fit the fixture. Fixing three group entities at ICL
with a shorter CT run moves **7.4%** of the index against the figures'
**8.6%**, on the appendix's own input; the search finds 65 compliant
candidates for that vector and 14 of them beat the published one on
turnover. Keeping the two entry points separate is what lets the fixture
be asserted to the last published decimal *and* the search be judged on
Appendix I's quality criteria.

**Citation:** MSCI 10/40 methodology, Appendix II title and figures 2–5;
sections 3.2 and 3.2.4.

**Pinning test:**
`tests/test_msci_10_40.py::test_the_search_beats_the_worked_example_on_its_own_input`
— asserts the published iteration's turnover is 0.086, the winner's is
0.074, and names the winner's pivots. It fails if anyone rewires the
search to reproduce the fixture.

## 15. Combining MSCI's three quality criteria

**Ambiguity:** Appendix I: "The best discrete solution will be based on
three quality criteria: lowest turnover, lowest maximum increase factor
and minimum distance from the Parent Index", and gives a formula for each.
It never says how a candidate that wins on one and loses on another is
ranked, nor how ties are broken.

**Choice:** lexicographic, in the order the appendix lists them —
turnover, then maximum relative increase, then distance — with the first
candidate found winning an exact three-way tie, which makes the result
deterministic given Appendix I's stated search order (cap pivot, then high
pivot, then low pivot).

**Reasoning:** the appendix lists the criteria in an order and calls the
first one "lowest turnover", matching section 2.2, which makes minimising
turnover a *guiding principle* of the methodology while tracking error
(criterion 3) is section 2.3's. Lexicographic ordering is the only
combination that needs no weights the document does not supply. The later
criteria are not decoration: turnover ties are common — the appendix's own
input has several candidates at 0.074 — so the maximum-increase criterion
is what actually picks the winner there.

**Citation:** MSCI 10/40 methodology, Appendix I "Quality Criteria";
sections 2.2 and 2.3.

**Pinning tests:**
`tests/test_msci_10_40.py::test_the_search_beats_the_worked_example_on_its_own_input`
— the winner it names, `cap 3, high 5, low 11`, ties five other candidates
on turnover 0.074 and is separated from them only by the second criterion,
on which it scores 0.064 against their 0.071 to 0.154.
`tests/test_msci_10_40_properties.py::test_the_search_terminates_inside_the_published_enumeration`
asserts the tie-break is deterministic across runs.

## 16. "brings a group entity to the CT or ICL value"

**Ambiguity:** Appendix II abandons an iteration when the proportional
allocation "brings a group entity to the CT or ICL value". Read as a test
on the *allocated* weight, it also fires for an entity that was already
resting on a limit and was not moved at all — the allocation factor being
1. Read as a test on the *movement*, it does not.

**Choice:** the literal reading — the check is on the allocated weight of
every variable cap, whether or not the factor moved it.

**Reasoning:** the appendix says why the rule exists, and the reason
applies either way: "Bringing a group entity to the same value as a pivot
(CT or ICL) will be equivalent to exploring another pivot combination.
This is performed in any event because the process iterates through all
possible pivot positions." It is a de-duplication device, and nothing is
lost by it. If variable entity *j* is allocated exactly CT, the
combination that puts *j* in the CT block instead yields the *identical*
vector: with `f = 1 + F/V`, `orig_j × f = CT` gives `orig_j − CT =
−orig_j·F/V`, so the other combination's factor is `1 + (F + orig_j −
CT)/(V − orig_j) = 1 + F(V − orig_j)/(V(V − orig_j)) = f`. The block
version is reachable, because entities allocated exactly CT are adjacent
in rank to a block already at CT, and it does not abandon on *j* because
*j* is no longer variable.

The consequence is visible and would look like a bug without this entry: a
*compliant* index containing a name that rests on ICL or CT is not solved
by the do-nothing combination at all. It still comes back untouched — a
different combination reproduces it exactly, at zero turnover.

**Citation:** MSCI 10/40 methodology, Appendix II, "Fixing weight set and
allocation" (final paragraph) and the paragraph following it.

**Pinning tests:**
`tests/test_msci_10_40.py::test_the_do_nothing_combination_is_abandoned_by_a_name_on_a_limit`
— two compliant vectors, one with a name on ICL and one with a name on CT;
`cap_at_pivots` refuses the do-nothing combination for both, and the
combination that fixes the resting name returns them at zero turnover.
`::test_an_already_compliant_index_comes_back_untouched` asserts the
outcome the reading has to preserve, over all three vectors.

## 17. Appendix I rule 6, "the sum of weights between low and high pivots"

**Ambiguity:** rule 6 bounds the iteration: "The sum of weights between low
and high pivots cannot exceed (group entity's sum)-(cap pivot position *
ICL)". Which weights — the entities' original weights, or the CT they are
being forced to?

**Choice:** the forced weights, so the rule reads `(low − high + 1) × CT +
cap × ICL ≤ 1`.

**Reasoning:** the rule is a feasibility bound on the enumeration, and only
the forced reading is one: what has to fit inside the index alongside the
cap block is what the CT block will *weigh after fixing*, which is CT
apiece. Under the original-weight reading the bound would let through
combinations whose fixed weights already exceed the index, which the
fixing step then hands a large negative allocation — candidates that are
rejected a few lines later anyway. Both readings are prunes and neither
can admit a non-compliant result, so the choice costs nothing but search
time; the forced reading is the one that makes the rule do its job.

**Citation:** MSCI 10/40 methodology, Appendix I, "Iteration" rule 6.

**Pinning test:**
`tests/test_msci_10_40_properties.py::test_the_search_terminates_inside_the_published_enumeration`
— derives the enumeration bound from rules 4 and 6 independently of the
engine and asserts the search stays inside it.

## 18. MSCI 10/40 *is* idempotent, and why that is not luck

**Ambiguity:** none — this entry records a property that was *verified*
rather than assumed, because the analogous assumption was false for rule
4.5 (section 12) and passed for a long time only because the strategy
rarely reached the region that breaks it.

**The property:** capping an index under this engine and capping the
result again returns the same weights, with every capping factor at 1.

**Why it holds:** the procedure minimises turnover first (section 15), and
a compliant vector always admits a candidate of turnover zero. Given a
compliant `w`: the names sitting exactly on ICL are the heaviest in `w`
and there are at most `CCL/ICL` of them (any more would breach the
combined cap on their own), so they are exactly the top of the ranking and
form a legal cap block; the names sitting exactly on CT are equal, so they
occupy a contiguous run of ranks and form a legal CT block, and it starts
below the cap block because ICL > CT. That combination has a fixing weight
of zero, an allocation factor of 1, no variable cap resting on a limit
(they are all in the blocks — see section 16), an area weight already
inside CCL, and no rank crossing. It reproduces `w`, at turnover 0, which
nothing can beat.

**Measured (2026-08-17):** 2,000 vectors of 19–32 group entities, drawn
from the property suite's strategy: re-capping moved weight on **none** of
them, worst drift 6.9e-17 of index weight — float dust, not a spin.

**Citation:** MSCI 10/40 methodology, Appendix I "Quality Criteria"
(turnover first) and Appendix II's abandonment rule; contrast with
DECISIONS.md section 12 for rule 4.5.

**Pinning tests:**
`tests/test_msci_10_40.py::test_capping_is_idempotent` — the appendix's own
input, capped twice.
`tests/test_msci_10_40_properties.py::test_capping_is_idempotent` — the
assertion over generated vectors that section 12 had to withdraw for rule
4.5, and that this engine can carry.

## 19. Capping factor convention for rule 4.2

**Ambiguity:** none in the guide — it states the formula outright — but it
contradicts the convention rules 4.3, 4.4 and 4.5 use, so the difference is
recorded rather than smoothed over. `invariants.factors_valid` asserts
`c ∈ (0, 1]`, which is what E.13 gives for single- and two-level capping.
That is false here.

**Choice:** rule 4.2's capping factors are E.12's `c_i = w_i*/w_i` — final
weight over **uncapped** weight — may exceed 1, and are checked with
`invariants.factors_positive` and `factors_reproduce_weights`, not
`factors_valid`.

**Reasoning:** the guide gives the formula directly, in Step 6: "The capping
concludes with final weights w_i* for company i in the Index. In order to
weight the companies in the index a capping factor c_i is calculated for
each company i (see Appendix B). c_i = w_i*/w_i (E.12)". There is no
renormalisation to pull it back under 1, and there is nothing for one to do:
Appendix B's index algorithm is `Σ(p e s f c)/d`, so a factor above 1 on a
company the capping *lifted* is exactly what makes that company's share of
the index come out at w_i*. Every rule 4.2 run that caps anything at all
produces factors above 1, including a run that stops at Step 1's
short-circuit — the companies that took the redistributed weight carry
`c > 1` by construction.

Note this is the same shape as MSCI's convention (section 13) and for the
same reason, arrived at from the opposite direction: MSCI's factors exceed 1
because its procedure forces entities *up* onto a limit, FTSE's because
rule 4.2 publishes the raw final-over-original ratio rather than E.13's
renormalised one.

**Citation:** guide v5.2 rule 4.2 Step 6 (E.12) and Appendix B; contrast
rule 4.4's E.13.

**Pinning tests:**
`tests/test_regulatory.py::test_step_one_alone_is_final_when_the_capping_target_is_satisfied`
— A's factor is 0.20/0.25 = 0.8 and every lifted name's is 16/15 > 1, which
`factors_valid` would reject.
`tests/test_regulatory.py::test_the_small_index_capping_factors_are_final_over_uncapped`
— pins the *denominator*: A entered at 30%, was capped to 20% by step 1 and
finished on 20%, so its factor is 20/30 and not 1.
`tests/test_regulatory.py::test_the_capping_factors_rebuild_the_capped_weights`
and `tests/test_regulatory_properties.py::test_the_factors_are_positive_and_rebuild_the_capped_weights`
pin the guarantee that replaces `factors_valid`, against masses on a
different scale from the weights.

**Carve-out (2026-08-17): this entry is about the eight six-step
variants.** UCITS 30/18 carries no aggregate bullet, so `cap_regulatory`
delegates it to `cap_two_level` — rule 4.3, which is what 4.2.1 states it
as — and the result therefore carries rule 4.3's E.13 factors,
renormalised into `(0, 1]`. So `factors_valid` is the right check for that
one variant's output and the wrong one for the other eight, and a caller
that branches on the convention has to branch on the variant. The choice
above is unchanged; what is recorded here is the scope it always had and
did not state.

**Pinning test for the carve-out:**
`tests/test_regulatory.py::test_ucits_thirty_eighteen_is_delegated_to_rule_four_three`
— asserts that `cap_regulatory(w, UCITS_30_18)` equals `cap_two_level(w,
0.30, 0.18)` in weights, factors and iterations, so the factors this note
describes are exactly the ones `_engine.capping_factors` derives for rule
4.3.

## 20. What Step 2 discards

**Ambiguity:** Step 2 ends "The weights that are capped at y% in Step 1 are
discarded." Discarded from what? Two readings:

* **(A) the companies are discarded from G** — a company capped at y% in
  Step 1 cannot be in the top group;
* **(B) the weights are discarded from the rest of the procedure** — Step
  1's output is used to rank and to select G, and then dropped in favour of
  the uncapped weights.

**Choice:** (B). G is selected from the full ranking, y%-capped companies
included, and Steps 3 to 6 are computed from the uncapped weights w.

**Reasoning:** reading (B) is what the following text does. Step 3's large
branch (4.2.2) caps "any company whose **uncapped** index weight is greater
than 4.5%"; its small branch defines v as "the largest **uncapped** weight
of all companies that are not in the top group G"; Step 4 opens "Let w_i be
the uncapped weight for company i"; E.6 and E.7 take w_i; and E.12 divides
by w_i. Step 1's vector is referred to exactly twice — by Step 1's own
short-circuit test and by Step 2's ranking — and never again, which is
precisely what "are discarded" describes.

Reading (A) also destroys the result. A company capped at y% is the heaviest
in the index; excluded from G it lands in T, where it is the company with
the highest uncapped weight, so it is Step 5a's h and E.7 puts it on exactly
4.5% — while companies a third of its size are elevated to y%. On the worked
case of `SMALL_CASE` that means A, entering at 30%, would finish below C,
entering at 14%.

Note reading (B) makes Step 3's *large* branch indifferent to the choice
anyway, which is worth knowing before anyone tries to test it: a company
capped at y% in Step 1 is above 4.5% on either basis and is therefore capped
at 4.5% by Step 3, so it is never in the free set; every company that *is*
free was scaled by one common Step 1 lift, so its share of the free mass —
and hence its w' — is identical whichever vector Step 3 starts from. The
choice is observable only in Steps 4, 5 and 6, which take w directly.

**Citation:** guide v5.2 rule 4.2 Steps 2, 3 (4.2.2), 4, 5a and 6.

**Pinning test:**
`tests/test_regulatory.py::test_companies_capped_in_step_one_stay_in_the_top_group`
— asserts A, B and C are the group and that the finishing order matches the
entering order. Under reading (A) A finishes at 4.5%.

## 21. The `< 23` branch's w' is an assignment, not a capping loop

**Ambiguity:** Step 3's small branch gives w' as a formula — 4.5% inside G,
`w_i/v × 4.5%` outside it — and then adds the same paragraph its large
branch uses: "Any company whose uncapped index weight is greater than w'
will be capped at w' ... This process is repeated until no company weight
exceeds w'."

**Choice:** w' is the formula's assignment. The paragraph is not run as a
cap-and-redistribute loop.

**Reasoning:** it cannot be one. Every level the formula produces is at most
4.5% — 4.5% inside G, and `w_i/v ≤ 1` outside it — so the levels total at
most `n × 4.5%`, which is below 100% for every `n < 23`. A
cap-and-redistribute loop against those levels caps every company in turn
and then has nowhere to put the excess; it raises `InfeasibleCapError` for
*every* index the branch exists to serve.

That is also the reason the branch exists, and it explains the guide's 23:
`n × 4.5% ≥ 100%` first holds at n = 23 (22 × 4.5% = 99%). The large branch
caps at 4.5% because it can; the small branch scales instead because it
cannot. `BRANCH_COMPANIES` carries the derivation.

A second, independent confirmation comes from E.2.1. It is used "with
u < 4.5%", and its `|w_k' - u|` offset is the only thing separating it from
E.2.2: with `w_k' = u` the offset is zero and E.2.1 *is* E.2.2. A reading
where a company is left at its own weight rather than assigned 4.5% would
give `w_k' = u` and make the guide's two-branch formula pointless.

**Citation:** guide v5.2 rule 4.2 Step 3, "Indices with less than 23
companies", against 4.2.2 and E.2.1.

**Pinning tests:**
`tests/test_regulatory.py::test_the_full_procedure_on_a_small_index` — the
worked 15-company case, whose step 3 assigns w' = 4.5% to G and
`0.9 × w_i` outside it. A redistributive reading raises instead of
returning.
`::test_the_two_branches_agree_on_the_group_and_differ_on_the_tail` pins
that the 23-company boundary changes step 3 and step 5 and nothing else.

## 22. Step 5a when d_h is zero

**Ambiguity:** "If d_h is zero then the capping is complete and this step 5a
is skipped." E.7's `a` is `1/d_h × (...)`, so it is undefined there — but
"skipped" cannot mean the companies in T keep their w', which sums to
`1 - Σ_G w'` rather than to `1 - z%` and would leave the index off 100%.

**Choice:** the `a × d_i` term is dropped and E.5 runs without it, leaving
`w_i* = (1 - z%) × w_i'/Σ_T w'` — the plain pro-rata scaling of T onto what
the top group left.

**Reasoning:** it is the limit of the formula and the only reading that
conserves the index. It is also what the situation means: `d_h = 0` says the
largest company in T has the same share of T after the 4.5% capping as
before it, which happens exactly when Step 3 capped nobody in T and simply
lifted them all by one common factor. Their relative weights are then
untouched, there is nothing for the adjustment to correct, and "the capping
is complete" is a fair description of it.

**Citation:** guide v5.2 rule 4.2 Step 5a, final sentence; E.5 and E.7.

**Pinning test:**
`tests/test_regulatory.py::test_step_five_a_is_skipped_when_the_intermediary_weights_moved_nobody`
— 24 companies with nothing outside G over 4.5%, so every `d_i` is zero;
D finishes on `52% × 0.017/0.34 = 2.6%` and the tail on 2.47%, and the trace
records the skip. Any reading that leaves T on w' fails `sums_to_one`.

## 23. Step 5b when every company in T is already at 4.5%

**Ambiguity:** E.10's `d_i = (4.5% - w_i')/Σ_T(4.5% - w_j')` is 0/0 when
every company in T carries `w_i' = 4.5%`.

**Choice:** equal shares, `d_i = 1/|T|`.

**Reasoning:** by the small branch's own formula, `w_i' = w_i/v × 4.5%`, so
`w_i' = 4.5%` for every company in T means `w_i = v` for every one of them —
they all carry the *same* uncapped weight. Equal shares is then the only
choice that does not depend on an ordering the guide never mentions, and it
is the symmetric limit of E.10.

This is not a corner case reached only by adversarial input: it is what a
flat tail gives, and the flat tail is the natural way to write a worked
example.

**Citation:** guide v5.2 rule 4.2 Step 5b, E.9 to E.11, and Step 3's small
branch.

**Pinning tests:**
`tests/test_regulatory.py::test_the_full_procedure_on_a_small_index` — its
twelve tail names are not all equal (D enters at 5%, the rest at 2.6364%),
so E.10's shares are 0 for D and 1/11 for the others and the equal-share
fallback must *not* fire.
`::test_the_group_is_elevated_by_e_two_one_when_its_smallest_is_under_the_threshold`
has a wholly flat T and must take the fallback, landing every one of its
twelve names on 52%/12. A uniform-share implementation fails the first, and
one that raises on 0/0 fails the second.

## 24. E.2 and E.3 when the shares sum to zero

**Ambiguity:** E.2.1's numerator, `|w_k' - u| + w_i - w_i'`, is zero for the
company holding u — that is what the offset is *for*. When an E.3 round pins
every other member of the top group at y%, that company can be the only one
left below y%, and the shares then sum to zero with a positive amount still
to distribute.

**Choice:** equal shares, as in section 23.

**Reasoning:** the amount to distribute is fixed by conservation — E.2 and
E.3 both hold the group at exactly z% — so with one company left below y%
the split is forced whatever basis is used, and equal shares is the reading
that also covers the (rarer) case of several. The alternative, refusing, is
worse: it fails on inputs the procedure otherwise handles correctly, and the
answer it refuses to give is the only arithmetically possible one.

Note that the *first* E.2 pass cannot reach this: the procedure only gets
past Step 1 if some company exceeds 4.5% after the y% capping, and the
heaviest such company is always in G, so at least one share is positive.

**Citation:** guide v5.2 rule 4.2 Step 4, E.2.1 and E.3.1.

**Pinning test:**
`tests/test_regulatory.py::test_the_group_is_elevated_by_e_two_one_when_its_smallest_is_under_the_threshold`
— A 40%, B 30%, C 4.4%: E.3 pins A, then pins B, and leaves C alone below y
with a share of zero. C takes the last 3.5 points and the group lands on 48%
exactly. An implementation that raises here cannot cap the vector at all.

## 25. Rule 4.2's aggregate target is not always reachable

**Ambiguity:** none — this records a *limitation of the published
procedure*, verified by measurement, so that it is not mistaken for a defect
in the engine and "fixed" into guide-divergence later.

**The behaviour:** rule 4.2 can return an index whose companies over 4.5%
total more than z%. Step 4 conserves the top group at exactly z%, so the
breach is always in the companies outside it: Step 5 hands T the remaining
`1 - z%`, and if there are not enough companies in T to carry it under 4.5%
apiece, some of them must finish above the threshold.

For Step 5b the condition is algebra. `w_i* = w_i' + a d_i` with
`d_i = (4.5% - w_i')/Σ_T(4.5% - w_j')` and `a = (1 - z%) - Σ_T w_i'`, so
`w_i* ≤ 4.5%` reduces to `a ≤ Σ_T(4.5% - w_j')`, which is exactly
`1 - z% ≤ |T| × 4.5%`.

**Why the guide's own floor does not prevent it:** Step 1's short-circuit
counts are exactly the feasibility floor `ceil(z/y) + ceil((1-z)/4.5%)` for
all eight variants (see
`tests/test_regulatory.py::test_the_minimum_company_counts_are_the_feasibility_floor`),
but that derivation assumes the *smallest* top group the target admits —
`ceil(z/y)` companies at y% each. A flatter index needs more companies to
reach z% cumulative, so Step 2 selects a larger G, T is correspondingly
shorter, and the floor no longer guarantees room. Worked case, RIC at its
floor of 15 companies, weights 16.85, 15.87, 11.49, 9.86, 8.67, 7.68, 7.30,
6.50, 5.35, 4.13, 3.82, 1.79, 0.54, 0.12, 0.03: Step 2 takes four companies
to reach 48%, leaving |T| = 11 against the 11.56 needed, and the eleven
finish between 4.55% and 4.94%. A compliant vector for 15 companies does
exist — three at 16% and twelve at 4.5% — so this is the procedure not
finding one, not the arithmetic being impossible.

**Choice:** publish what the procedure gives and document it. Guide fidelity
is the stronger constraint, and the alternative — re-selecting G, or
iterating Steps 2 to 5 — is nowhere in rule 4.2.

**Measured (2026-08-17):** 32,000 vectors of 15 to 45 companies across the
eight aggregate variants. 191 breached. The predicate
`(n - |G|) × 4.5% < 1 - z%` matched the breach **exactly**, with zero
mismatches in either direction. 60% of the breaches were at the variant's
own floor and none was more than 3 companies above it, so the reachable
region is narrow — but it is not empty, and it is widest for the variants
whose z is furthest above `4.5% × ceil(z/y)` (40 Act and RIC 22.5/45
between them account for 70% of the cases).

**Citation:** guide v5.2 rule 4.2 Steps 1, 2, 5a and 5b, and the capping
targets of 4.2.1.

**Pinning tests:**
`tests/test_regulatory_properties.py::test_the_aggregate_target_holds_whenever_the_tail_can_carry_it`
— asserts the target over generated vectors *under the predicate*, and
asserts the short-circuit branch in its own terms. It fails if the engine
stops meeting the target where it can.
`tests/test_regulatory.py::test_the_full_procedure_on_a_small_index` is the
case just inside the boundary: |T| = 12 against the 11.56 needed, and its
tail lands on 4.3182%.

## 26. Rule 4.2 is a fixpoint exactly when its output is compliant

**Ambiguity:** none — recorded because the analogous assumption was false
for rule 4.5 (section 12) and true for MSCI 10/40 (section 18), and this
engine sits between them.

**The property:** if `cap_regulatory` returns a compliant index, capping it
again returns it bit for bit with every factor at exactly 1. If it returns a
non-compliant one — the family of section 25 — the second run moves weight.

**Why it holds:** a compliant vector has nothing above y%, so Step 1's loop
does no rounds and leaves the weights untouched; the aggregate half of the
target then passes, so Step 1's own short-circuit fires — "they then become
the final weights of the index" — and Steps 2 to 5 never run. The equality
is exact rather than approximate because no arithmetic happens at all.

The converse holds for the same reason: a vector breaching the aggregate
fails Step 1's test, so the second run goes on to Step 2 and re-selects a
group from a different vector.

**Measured (2026-08-17):** 24,000 vectors across the eight aggregate
variants. Every compliant result re-capped to a drift of exactly 0.0; the
count of non-fixpoints equalled the count of aggregate breaches in every
variant, with a worst drift of 2.3e-2 of index weight.

**Consequence for callers:** cap once and publish. Do not loop to stability;
where the second run would move weight, it is because the first run's output
was not compliant, and a second pass does not make it so.

**Citation:** guide v5.2 rule 4.2 Step 1's short-circuit; contrast
DECISIONS.md sections 12 and 18.

**Pinning test:**
`tests/test_regulatory_properties.py::test_a_compliant_result_is_an_exact_fixpoint`
— asserts bit-for-bit equality and `c = 1` over generated vectors, gated on
compliance. Asserting it unconditionally is the mistake section 12 had to
withdraw for rule 4.5.

## 27. Stage one's "its weight is retained", and the 30% block ceiling

**Ambiguity:** Appendix C stage one is two sentences: "If stocks from reserve
lists are to be added, the weight of these stocks will be capped at 3% and
its weight is retained. The combined weight of the stocks drawn from the
reserve lists may not exceed 30% of the index." Neither says what "retained"
means, and neither says what to do when the combined weight *does* exceed
30%.

**Choice:** "retained" means pinned — a reserve-list addition holds its
stage-one weight through stages 2 to 4 and takes no part in any later
redistribution. Where the block exceeds 30%, it is scaled proportionately
onto exactly 30%.

**Reasoning:** on pinning, the alternative reading — cap at 3% and then let
the stock float up with everything else — cannot be right, because every
later stage redistributes onto the free companies and a stock left free would
be lifted straight back off its 3% cap. The 3% would then be a cap on an
intermediate vector nobody publishes. "Retained" is the word that stops that,
and pinning is the only mechanism in the procedure that does.

On the ceiling: the cap bites only above ten additions, since ten at 3% is
exactly 30%. Proportional scaling is the one adjustment that respects the
ordering rule 5.9.1 imposes on the reserve list itself — additions are ranked
by FTSE Indicated Dividend Yield, then by float market cap — where truncating
the list, or shaving the smallest additions, would silently re-rank it. It
also degrades continuously: eleven additions land on 2.727% each rather than
ten at 3% and one at nothing.

**Citation:** ground rules v3.7 Appendix C stage one; rule 5.9.2, "Each
constituent will be capped at 3% and in aggregate shall not exceed 30%";
rule 5.9.1 for the reserve list's own ranking.

**Scope note:** rule 5.9 maintains a reserve list only for the FTSE Nareit
All Mortgage Capped Index ("The FTSE All Mortgage Capped Index has a reserve
list (see rule 5.9 and Appendix B)"), so stage one is inert for every other
index in the series — including FTSE Nareit All Residential, which is the one
the reconciliation measures. `cap_nareit` takes `reserve_list` as an argument
rather than deriving it, because which stocks were drawn at a given review is
not recoverable from a weight vector.

**Pinning tests:**
`tests/test_nareit.py::test_reserve_list_additions_are_capped_at_three_percent_and_pinned`
— R1 finishes on exactly 0.03 while the tail it would otherwise have floated
with is lifted from 0.43 to 0.52.
`tests/test_nareit.py::test_a_reserve_stock_already_under_three_percent_is_pinned_not_cut`
— separates the two halves of "capped ... and retained": nothing is cut, and
the stock still does not float.
`tests/test_nareit.py::test_the_reserve_block_is_scaled_back_to_thirty_percent`
— eleven additions, 33% before the ceiling and 30/11 apiece after it.

## 28. What "the top capping weight will be revaluated" revaluates

**Ambiguity:** footnote * of Appendix C reads, in full, "In the case more
than two companies require 22.5% capping, then the top capping weight will be
revaluated." Nothing else in the ground rules uses the phrase "top capping
weight", and the footnote states no procedure. Two readings are available:

* **(A) the *top capping group's* weight** — the 45% aggregate target is
  revaluated upward, because three companies at 22.5% already hold 67.5% and
  footnote ** forbids capping them further;
* **(B) the *capping weight* applied to the top companies** — the 22.5% level
  itself is revaluated downward for the group, so that the 45% target is
  reachable after all.

**Choice:** (B). When more than two companies were capped at 22.5%, footnote
** is suspended for the top capping group and its members are scaled
proportionately onto 45% like any other group members. With three companies
at the cap the group is exactly those three, so each finishes on 15%.

**Reasoning, in order of weight:**

*The asterisk's position.* The marker sits in stage two, on the phrase "is
capped at 22.5% capping weight\*" — not in stage three, and not on the 45%.
"Capping weight" is the document's own term for the level a company is capped
at, introduced in that same sentence. "The top capping weight" is therefore
most naturally the capping weight of the top companies, which is reading (B).
Stage three's compound noun is "top capping **group**", and the footnote does
not use it.

*The objective.* Appendix C opens by stating what the capping is for: "to
achieve no greater than 22.5% cap in any stock and all stocks above 5% to not
exceed 45%". Reading (B) meets both halves. Reading (A) abandons the second
by construction — it publishes an index whose top group holds 67.5% — and a
footnote that exists to resolve an infeasibility should be read to serve the
objective where the text permits.

*The trigger is exactly the infeasibility.* "More than two" is not an
arbitrary threshold. Two companies at 22.5% accumulate to exactly 45.0%,
which stage three's target still accommodates; three accumulate to 67.5%,
which no capping of the *other* members can bring back while footnote ** is
in force. The footnote fires precisely where footnote ** makes stage three
unreachable, which is what an exception to footnote ** would look like.

*The ambiguity collapses in practice.* Where the footnote fires, the top
capping group is always exactly the top three companies — the accumulated
weight is 22.5%, then 45.0% (not *greater than* 45%), then 67.5% — and all
three are at the cap. So "scale the group proportionately" and "solve for the
level that makes the group total 45%" are the same computation on equal
weights, and both give 15%. The choice between mechanisms inside reading (B)
does not have to be made.

**What is *not* fixed, and is published instead.** With four or more
companies at 22.5%, the fourth ranks below the group, so stage three never
sees it and footnote ** stops stage four capping it. The companies over 5%
then total 67.5% and the objective is missed. Appendix C has no sentence that
resolves this, so `cap_nareit` publishes the breach and says so in its last
trace line rather than inventing a fifth stage — the same posture rule 4.2
takes in section 25.

**Citation:** ground rules v3.7 Appendix C, footnotes * and **, and the
objective paragraph above the stages.

**Pinning tests:**
`tests/test_nareit.py::test_more_than_two_companies_at_the_cap_revaluates_the_capping_weight`
— three at the cap, each finishing on exactly 0.15, and the objective met.
`tests/test_nareit.py::test_exactly_two_companies_at_the_cap_do_not_revaluate`
— the other side of "more than two": A and B hold 0.225 apiece.
`tests/test_nareit.py::test_a_company_left_at_the_cap_outside_the_group_misses_the_objective`
— the four-company shape, asserting the breach is published rather than
patched.
`tests/test_nareit_properties.py::test_the_objective_is_missed_exactly_when_four_companies_reach_the_cap`
— asserts the predicate in both directions over generated vectors, so neither
a missed breach nor a spurious one passes. Measured 2026-08-17 over 200
vectors of 23 to 60 companies: no mismatch in either direction.

## 29. Stage three's stop test, its 4.5% floor, and stage four's "uncapped"

**Ambiguity:** three small gaps in stages three and four, recorded together
because they interact.

* Stage three: "If the lowest-ranked company in the top capping group is less
  than 5%, no further capping is needed." Does stage four still run?
* Stage three: "If the result of this round of capping causes any issues in
  the top capping group to fall below 4.5%, the weights of those companies
  will be capped at 4.5%." Is the group then re-proportioned back onto 45%?
* Stage four caps "the remaining lower ranking **uncapped** companies". What
  makes a company uncapped?

**Choices:** the stop test ends the procedure, stage four included. The 4.5%
floor is one pass with no re-proportioning after it, so the group can close
above 45%. "Uncapped" means not already pinned by stages 1 to 3.

**Reasoning.** On the stop test, "no further capping is needed" is
unambiguous English, and it is *true*: the test is exactly the appendix's own
objective. If the group's lowest-ranked member is under 5%, every company
over 5% sits in a strict prefix of the group, and a strict prefix accumulates
to no more than 45% by the way the group was chosen — otherwise the group
would have ended sooner. So the objective already holds and stage four, whose
purpose is to make the companies over 5% coincide with the group, has nothing
to do.

On the floor, the sentence is an assignment with no "repeat" and no
"reweight" after it, unlike stage three's own opening sentence, which says
"Reweight and re-rank" in as many words. Re-proportioning would also cascade:
lifting one member and re-scaling the rest can push a second member under
4.5%. Taking it literally means the group can close above 45% — 49.5% in the
worked case — and the appendix accepts that, because the floored companies
land at 4.5%, under the 5% threshold the objective is written against. The
objective therefore still holds; it is only the 45% *group* figure that
moves.

On "uncapped", the reading is forced by footnote ** for the one company it
matters for — a company capped at 22.5% outside the group — and is
descriptive everywhere else, since companies below the group are not touched
by stages 1 to 3 in any ordinary index.

**Citation:** ground rules v3.7 Appendix C stages three and four, and the
objective paragraph.

**Pinning tests:**
`tests/test_nareit.py::test_no_further_capping_when_the_groups_lowest_member_is_under_five`
— the vector is returned untouched with every factor at 1, which fails if
stage four runs.
`tests/test_nareit.py::test_the_four_and_a_half_floor_lifts_a_member_off_the_proportional_cap`
— the group closes at 49.5% and the objective is still met.
`tests/test_nareit.py::test_a_company_left_at_the_cap_outside_the_group_misses_the_objective`
— pins "uncapped" against footnote **.

## 30. Capping factor convention for Appendix C: `(0, 1]` survives the floor

**Ambiguity:** none in the ground rules, which say nothing about capping
factors at all. Recorded because the answer is not the one the procedure
looks like it should give, and because the two engines either side of it
disagree: rules 4.3/4.4/4.5 produce factors in `(0, 1]`, while rule 4.2
(section 19) and MSCI 10/40 (section 13) produce factors above 1.

**Choice:** Appendix C's factors are in `(0, 1]`. `invariants.factors_valid`
applies, and is what the tests assert — not the weaker `factors_positive`.

**Reasoning.** Stage three's floor sentence is the reason to doubt it: "the
weights of those companies will be capped at 4.5%" sets a company's weight
*up*, off the value the proportional cap gave it. That is structurally the
same move as MSCI's assignment of a group entity onto its limit, which is
exactly why MSCI's factors exceed 1.

It cannot produce a factor above 1 here, and the stop test is why. Stage
three only runs when the group's lowest-ranked member is at least 5%; every
other member is at least that; so **every** group member meets the 4.5% floor
from above, and being set to 4.5% is a cut, not a lift. The floor lifts a
company relative to its *proportionally capped* weight and never relative to
the weight it entered stage three with.

That closes the argument for the whole procedure, because every other stage
is plainly downward: stage one caps at 3% or scales the block down, stage two
caps at 22.5%, stage three's proportional scale is strictly below 1 (the
group's members accumulate to more than 45% by construction, so what is left
for them is less than what they hold), and stage four caps at 4.5%. Every
company is therefore either pinned at or below where it stood, or free and
lifted — and `_engine.capping_factors`' anchor puts the free companies on
exactly 1, so nothing can land above them.

A consequence worth stating: the group's total weight never *rises* during
stage three, so the companies outside it are never scaled down. That is what
makes the uncapped companies in a published Nareit index a single common
ratio against an uncapped proxy, which is the whole basis of the
reconciliation in `docs/reconciliation.md` — and it is why a published name
sitting *above* that ratio (see the WELL finding) cannot be the product of
this appendix.

**Citation:** ground rules v3.7 Appendix C stages one to four; contrast
DECISIONS.md sections 13 and 19.

**Pinning tests:**
`tests/test_nareit.py::test_the_floor_does_not_put_a_capping_factor_above_one`
— asserts `factors_valid` on the worked floor case, where the floored company
is lifted off a proportional share of zero and still finishes at 0.535.
`tests/test_nareit_properties.py::test_every_capping_factor_stays_inside_zero_to_one`
— `factors_valid` over generated vectors. Measured 2026-08-17 over 200
vectors of 23 to 60 companies: no factor outside `(0, 1]`.
`tests/test_nareit_properties.py::test_the_uncapped_companies_are_lifted_pro_rata`
— the pro-rata half of the argument, which is what fixes the anchor.

## 31. Appendix C is a fixpoint exactly when its output meets the objective

**Ambiguity:** none — recorded because the analogous assumption was false for
rule 4.5 (section 12), true for MSCI 10/40 (section 18) and conditional for
rule 4.2 (section 26), so it has to be checked rather than inherited.

**The property:** if `cap_nareit` returns an index that meets Appendix C's
objective, capping it again returns it bit for bit with every factor at
exactly 1. If it returns one that misses — the four-at-the-cap family of
section 28 — the second run moves weight.

**Why it holds.** A compliant vector has nothing above 22.5%, so stage two
caps nothing and pins nothing. Stage three then re-ranks and looks for the
company at which the accumulated weight first passes 45%. After a completed
first run the group holds at least 45% and every company outside it is at
most 4.5%, so that company is either the first one outside the group — at
most 4.5% — or a member the floor put on exactly 4.5%: the non-floored
members accumulate to *less* than 45%, because the floored members'
proportional weights were positive, so the crossing cannot happen at one of
them. Either way the group's lowest-ranked member is under 5%, the stop test
fires, and the input dictionary is handed back. The equality is exact rather
than approximate because no arithmetic happens at all. A run that stopped
early is a fixpoint for the plainer reason that it changed nothing.

**Why the converse holds.** In the four-at-the-cap shape the fourth company
keeps 22.5% while the revaluated group members drop to 15%, so on the second
run the fourth company is the *largest* name in the index. The re-ranking
builds a different group around it, that group's lowest member is 15%, the
stop test does not fire, and the procedure caps.

**Measured (2026-08-17):** 200 generated vectors of 23 to 60 companies. Every
compliant result re-capped to exact equality with every factor at 1.0 and
zero iterations.

**Consequence for callers:** cap once and publish. Where a second run would
move weight it is because the first run's output missed the objective, and a
second pass does not repair it — it produces a different non-compliant index.

**Citation:** ground rules v3.7 Appendix C stage three's stop test; contrast
DECISIONS.md sections 12, 18 and 26.

**Pinning test:**
`tests/test_nareit_properties.py::test_a_result_that_meets_the_objective_is_an_exact_fixpoint`
— asserts bit-for-bit equality and `c = 1`, gated on the objective. Asserting
it unconditionally is the mistake section 12 had to withdraw for rule 4.5.

## 32. The reconciliation's proxy basis, weight column and anchor

**Ambiguity:** nothing published governs any of this — reconciling an engine
against a fund's holdings file is our construction, not FTSE's. Three choices
inside it move the numbers, so each is recorded with a reason that does not
depend on the result it produced.

**Choice 1 — the uncapped proxy is the parent fund restricted to the capped
index's names and renormalised.** USRT tracks the uncapped FTSE Nareit Equity
REITs Index over a superset of REZ's companies.

*Reason:* restriction changes the denominator and nothing else, so every ratio
between two of the parent's companies survives it. Since the capped index's
published weight is `c_i m_i / Σ c_j m_j` and the restricted proxy is
`m_i / Σ_J m_k` over the same name set J, their ratio is `c_i` times one
constant shared by every name. Any other basis differs by a constant and
therefore cannot move one company relative to another — which the tool now
*measures* rather than asserts: `proportionality_residual` between the
restricted-basis and whole-parent-basis ratio vectors comes out at
double-precision rounding on all three dates.

*Verified, not assumed:* containment is checked per date. `proxy_weights`
raises if the capped index holds a company the parent does not, because
dropping such a name would leave a proxy that looks right and is not. REZ is
wholly inside USRT on all three dates; REM shares no company with it at all,
which is why REM gets constraint checks and no factor recovery.

**Choice 2 — weights are built from `Market Value`, not from `Weight (%)`.**

*Reason:* the published `Weight (%)` column is rounded to two decimal places.
A 3% holding therefore carries three significant figures and a 0.10% holding
carries two. The measurement is aimed at four. `Market Value` is published to
the cent on positions in the tens of millions, so it carries nine or ten. The
argument is about the resolution of the instrument and is settled before any
result is computed: no measurement aimed at four figures can be made with a
column that holds three. This is why the reconciliation does not call
`holdings.weights_from_holdings`, and why `market_value_weights` lives in the
tool rather than widening the package's public surface.

**Choice 3 — the anchor is the median of the uncapped companies' ratios, with
the mass-weighted ratio reported beside it.**

*Reason:* the model says the uncapped ratios are a single number; what the
published files add is per-company replication discretion whose size grows as
the position shrinks. A median is a location estimator for a spike with a
tail. A mean — weighted or not — is pulled by the tail by construction, and
measurably is: the two anchors differ by 3.1e-4 relative on 2025-12-22, which
is a whole significant figure. Rather than pick one and bury the difference,
the document reports both and prints the gap, so a reader can see exactly how
much of the headline depends on the estimator.

*What stops this being circular:* the *set* of uncapped companies is taken
from the engine, not from the data. `cap_nareit` is run on the proxy vector
and the companies it leaves at `c = 1` are the ones the anchor is estimated
over. An engine that mistook a capped company for a free one would widen the
measured spread, not absorb it.

**Citation:** iShares holdings exports for REZ, REM and USRT; ground rules
v3.7 Appendix C; DECISIONS.md section 30 for why the uncapped companies share
one ratio at all.

**Pinning tests:** `tests/test_reconcile_lib.py` covers each helper offline on
synthetic fixtures —
`test_market_value_weights_normalise_over_the_equity_rows`,
`test_the_proxy_refuses_a_name_the_parent_does_not_hold`,
`test_the_proxy_preserves_the_parents_internal_ratios`,
`test_the_anchor_is_the_median_ratio_over_the_uncapped_names`,
`test_the_mass_weighted_anchor_is_the_free_blocks_own_lift`, and
`test_proportionality_residual_is_zero_for_proportional_vectors`.

## 33. How price drift is treated, and the window it is measured over

**Ambiguity:** a published holdings file is not the weight vector the capping
saw, so every comparison has to say what it does about the difference. Two
questions: how long is the gap, and what does it corrupt?

**Choice 1 — the drift window runs from the capping snapshot to the holdings
date, which is about eleven weekday sessions, not one.**

*Reason:* Appendix C states both ends. "Prices from the close of business on
the first Friday in March, June, September and December will be used" fixes
the snapshot; "The capping factors will be effective after the COB on the
third Friday" fixes when they take effect. A holdings file published on the
first business day after the effective date is therefore two weeks and a day
past the vector the capping actually used — not one trading day, which is what
counting from the *effective* date would give. `first_friday`, `third_friday`
and `weekday_sessions_between` compute the window per date rather than
assuming it. Exchange holidays are not netted out, so the session count is an
upper bound; that is the conservative direction, since it makes any
per-session drift quoted against it a lower bound.

**Choice 2 — a constraint breach is quantified as the relative return that
produces it, not as a raw weight difference.**

*Reason:* the index renormalises, so a company at weight `w` whose price
outruns the rest of the index by `g` finishes at `w g / (w g + 1 − w)` rather
than at `w g`. Inverting that gives the exact outperformance that takes a
constraint's limit to the weight actually published. It differs from the naive
ratio of the two weights by enough to matter — 22.5% observed at 22.92% needs
2.43%, not 1.87% — and quoting the naive number would understate every breach
in the document.

**Choice 3 — drift is excluded from the factor recovery entirely, by
construction and by measurement.**

*Reason:* this is the part that could have been hand-waved and is not. Both
funds publish on the same date and carry an *identical price* for every
company they share — measured, zero mismatches out of 40, 38 and 39 companies
on the three dates. Each side of the implied ratio is therefore
`quantity × price` over that fund's own total, and the price cancels company
by company: the ratio is a ratio of **share counts** and contains no price at
all. No amount of drift between the snapshot and the holdings date can move
it.

*The consequence, which cuts both ways.* The recovered factors are exact — the
eleven-session gap does not degrade them. But the engine cannot be asked to
*reproduce* them, because its stage decisions (which companies enter the top
capping group, what the proportional scale is) depend on the vector it is
given, and that vector is eleven sessions away from the one FTSE used. What
the engine can be checked on, and is, is **which companies it caps**: on all
three dates its capped set is exactly the set of companies whose implied
factor differs from the uncapped block's. The document says so in those terms
rather than presenting the factor-value gaps as engine error.

**Citation:** ground rules v3.7 Appendix C, "Application of capping at the
quarterly reviews"; the price columns of the REZ, REM and USRT exports.

**Pinning tests:**
`tests/test_reconcile_lib.py::test_the_capping_snapshot_is_the_first_friday_of_the_review_month`
and `::test_the_factors_take_effect_after_the_third_friday` pin the calendar;
`::test_weekday_sessions_count_the_days_the_prices_could_move` pins the
window; `::test_the_relative_return_inverts_an_actual_price_move` pins the
drift arithmetic by round-tripping a known 8% move through a renormalised
vector; `::test_price_disagreements_finds_names_the_two_files_price_differently`
pins the exclusion test itself.

## 34. The capping input is post-review shares at first-Friday prices

**Ambiguity:** Appendix C names its input but no published file contains it:

> The constituents used to calculate capping factors will be indicative
> constituents at the quarterly review. This will incorporate stocks
> additions/deletions, shares in issue updates and free float adjustments.
> Prices from the close of business on the first Friday in March, June,
> September and December will be used.

So the input is *post-review* share counts at *pre-review-date* prices. The
first-Friday holdings file has the right prices against the share counts that
were current on that day — before the review's shares-in-issue and free-float
updates. The effective-date file has the post-review share counts at the wrong
prices. Neither is the vector.

**Choice:** build it across the two files — `Quantity` from the parent fund's
**effective-date** file times `Price` from its **first-Friday** file,
renormalised (`reconcile_lib.shares_at_prices`).

**Reasoning:** a fully replicating fund holds shares proportional to its
index's float-adjusted shares in issue, and rebalances onto the review's new
ones at the effective date — so the effective-date file is where the
post-review share counts live. The price column is per-date and needs no such
argument. The product is exactly what the appendix describes.

**What this construction actually discriminates, stated exactly.** The rebuild
that lands on Appendix C's limits reduces algebraically to
`normalize(published_weight x price_first_friday / price_effective)` — the
capped fund's own published weights rolled back to first-Friday prices, in
which **the parent's share counts cancel identically**. Verified numerically:
the rebuild and the price-return rollback agree to 1.4e-17 on all three
reviews. So the rebuild does *not* validate the share-count half of this
construction, and an earlier draft of this section over-read it as if it did.

That makes the headline **more** robust, not less: the confirmation that the
published index sits on 22.5% and 45% at the capping snapshot depends only on
published weights and published prices, and is immune to every doubt about
share counts — including the parent-book drift section 33 of this file and
section 4 of `docs/reconciliation.md` measure.

What the construction *does* discriminate is the **engine's input**, which uses
the share counts and does not cancel: whether the capping input carries
effective-date (post-review) or first-Friday (pre-review) share counts. That is
a real choice, and it is settled in this section's favour by the appendix's own
words — "shares in issue updates and free float adjustments" are incorporated
into the indicative constituents the factors are computed from.

**Measured 2026-08-17, and quoted as a reference rather than as figures.**
With the plain first-Friday market-value proxy — pre-review share counts —
rebuilding from the published factors misses the individual cap and the >5%
aggregate on every review, by margins one to two orders of magnitude larger
than this construction's, and in no consistent direction. Those figures are
computed and published: each review's rebuild table in
`docs/reconciliation.md` section 3 carries a *rejected basis* row beside the
chosen one, so the contrast is regenerated from the fixtures rather than
recalled here. With this construction the same rebuild lands on **all three**
of the appendix's limits —
the individual cap, the >5% aggregate, and stage four's residual cap on the
heaviest company outside the block — on every review, to a fraction of a
percentage point.

The figures themselves are deliberately **not** restated here. They live in the
rebuild tables of `docs/reconciliation.md` section 3, which is generated from
the fixtures and regenerates byte-identically; an earlier draft of this entry
restated them by hand and got two of them wrong (it quoted the individual cap's
margin as though it applied to the aggregate, and rounded a residual-cap figure
that the document prints differently). Read them from the document, where they
are computed.

**Rejected alternative:** capping the *previous* capped index rather than the
uncapped one — a possible reading of "indicative constituents", since the
constituents of a capped index carry capping factors. Measured on the same
fixtures: median agreement of 1 significant figure and the capped set collapses
to one company on 2025-12-22 and to none on 2026-06-22. Rejected on the
measurement.

**Citation:** ground rules v3.7 Appendix C, "Application of capping at the
quarterly reviews".

**Pinning tests:**
`tests/test_reconcile_lib.py::test_shares_at_prices_builds_the_capping_input_vector`,
`::test_quantities_and_prices_read_the_two_columns_the_input_needs`,
`::test_shares_at_prices_refuses_a_name_it_cannot_value`.

## 35. The name set for the first-Friday input, and what is excluded

**Ambiguity:** the capping input's *name set* is "indicative constituents at
the quarterly review" — the roster the review produces. Two candidates are
available in the data: the capped fund's constituent set at the **effective
date** (post-review) or at the **first Friday** (pre-review). They differ
whenever the review adds or deletes a company.

**Choice:** the effective-date constituent set. Names in it that the
first-Friday parent file cannot price are **excluded and published by name
with the weight they carry**, rather than the review being refused.

**Reasoning on the name set:** "indicative constituents at the quarterly
review ... will incorporate stocks additions/deletions" says plainly that the
roster is the one the review produces, not the one it replaces. The
effective-date set is that roster.

**Reasoning on the exclusion, which departs from the refuse-don't-drop rule
used everywhere else here:** a company added at the review may not have been in
the parent index the fortnight before, so no first-Friday price exists for it
anywhere in the fixture set. Measured: this happens once — JAN and NHP joined
at the June 2026 review and are absent from the 2026-06-05 parent file,
together carrying 0.3951% of the index at the effective date. Refusing the
review would discard the only direct factor-value validation available for it,
which is a worse outcome than proceeding with 37 of 39 companies and saying so.

The reason refuse-don't-drop applies elsewhere and not here is worth stating,
because the distinction is the whole point of the rule. `proxy_weights` refuses
a missing name because dropping it would leave a result that *looks* complete —
nothing downstream could tell. Here the exclusion is a published column of the
summary table, carrying the excluded names and their weights, on every review
including the two where it reads "none". The failure mode the rule protects
against is silence, and this is not silent.

**What it costs — corrected, and it is larger than an earlier draft claimed.**
The excluded companies sit far below every capping threshold, so they cannot
change a stage decision; they act purely through the renormalisation. But that
is not negligible for the *rebuild*: a vector renormalised over 99.6049% of the
index inflates every weight in it by 1.003967, and on 2026-06-22 that single
factor accounts for the whole of the rebuild's apparent breach. Measured: the
raw rebuild gives WELL 22.5882% and the block 45.1763%, both about +0.392%
relative; dividing the inflation back out gives **22.4989% and 44.9978%**,
which makes that review the **tightest** of the three rather than the loosest.

So on the rebuild this exclusion is the *limiting* error on that date, not a
second-order one, and the document publishes the raw and corrected columns side
by side with the inflation factor computed rather than quoting only one. The
correction is not a free parameter: it is the retained share of the index,
measured from the published weights of the two excluded companies.

The residual uncertainty is what those two companies' weights were at the
*first Friday* rather than at the effective date, which no file gives. A ±20%
shock to both moves the corrected figures by under 0.05pp — an order of
magnitude smaller than the correction itself, and well inside the margin by
which the corrected values clear the limits.

**Citation:** ground rules v3.7 Appendix C, "Application of capping at the
quarterly reviews"; contrast `reconcile_lib.proxy_weights`.

**Pinning tests:**
`tests/test_reconcile_lib.py::test_shares_at_prices_refuses_a_name_it_cannot_value`
pins the refusal at the helper level — the exclusion is the *caller's* decision
and is rendered in the summary table's `excluded` column, which reads "none" on
two of the three reviews and names both companies with their weights on the
third.
