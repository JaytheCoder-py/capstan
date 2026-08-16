# DECISIONS

Every choice the published spec fails to make, recorded here: ambiguity,
choice, citation, and the pinning test that locks it in. Rows marked
*pending* have their pinning test added when the relevant engine task lands.

## 1. Tie-breaking in group selection and "n-th largest"

**Ambiguity:** the capping guide's ranking language ("largest", "second
largest", ...) does not specify what happens when two companies have equal
weight.

**Choice:** rank by weight descending; ties broken by stable input order
(the order names first appear in the input mapping).

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries" §1.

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

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries"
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

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries"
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

**Measured headroom (2026-08-17, single-level engine):** 20,000 random
vectors of 3–200 names with uniform masses and feasible caps peaked at **6**
rounds. Adversarial input is much closer to the bound: geometrically decaying
masses (ratio 0.5) at the tightest feasible cap (`1/n`) took **37** rounds at
n=200 and **76** at n=500, and *exceeded* 100 at n=1000, where the engine
raises `ConvergenceError`. The bound is therefore correct for review-sized
universes but is not a safe upper bound for a Russell-scale universe at a cap
near `1/n`. Revisit when an engine is pointed at a full index — see the Task 3
report.

## 4. Rule 4.3 redistribution basis

**Ambiguity:** the two-level rule (4.3) specifies that excess weight from
capped companies is redistributed across uncapped companies, but does not
state the redistribution basis.

**Choice:** pro-rata by weight, documented here as an inference (not
stated explicitly in the guide).

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries"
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

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries"
§5; FTSE Russell Capping Methodology guide v5.2 (June 2026).

**Pinning test:** *pending* — added with regulatory capping (Task 6).

## 6. Engine input granularity

**Ambiguity:** real-world index constituents may have multiple share
lines (e.g. multiple share classes) per company, but the capping rules are
expressed in terms of company-level weights.

**Choice:** capping engines take company-level weight vectors as input;
`lines.py` combines share lines into company weights before capping (guide
§3.2.1).

**Citation:** capstan build plan, 2026-08-16, "DECISIONS.md seed entries"
§6.

**Pinning test:** *pending* — added with `lines.py` (Task 7).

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
