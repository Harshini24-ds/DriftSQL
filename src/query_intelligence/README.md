# QIM supported scope and pre-Month-4 review

QIM has a hybrid interpretation entry point using the installed local model and a deterministic fallback. See [Hybrid QIM](../../docs/QIM_HYBRID.md) for usage and validation. The bounded parser described below remains the fast path. A GENERATE decision validates evidence for an interpreted intent; full natural-language understanding still needs independent evaluation.

## Supported examples

- Single-table counts using count, how many, or number of (including total number of).
- Sum/average over explicitly recognized fields.
- Existing verified column and join-key grouping patterns in the 20-question regression set.
- One positive equality predicate on order_status using the recognized status literals. Retrieved VALUE evidence still validates the requested value; the parser does not establish that it exists.

## Explicit unresolved details

Date/relative-time and numeric/comparison patterns detected by the guards remain in unresolved_terms with the original question. Ranking, trend, comparison, unbound grouping, ambiguous short field aliases, detected negation/disjunction, and unsupported explicit predicate clauses also remain unresolved. They must return through clarification and EEVA rather than directly permit generation. These guards do not constitute complete recognition of every possible natural-language condition.

The follow-up coverage guard also accounts for schema phrases actually used in the intent and a small supported request grammar. Unaccounted words produce `unparsed_detail:<original question>`. Unicode words remain visible to this guard. Unparsed multi-table requests need an explicit supported grouping or verified lookup-presence pattern. This closes the observed customer/location condition-loss gaps without pretending to infer those filters.

For example, `How many delivered orders belong to customer abc?` preserves the parsed delivered-status filter but also retains the unparsed condition and reaches CLARIFY. `Count orders from Sao Paulo` also reaches CLARIFY. Approved source refresh alone cannot remove these intent markers. This conservative grammar may clarify harmless unfamiliar phrasing; lexical coverage is not a proof of full semantic equivalence.

The hybrid path adds schema-grounded scalar filters and server-normalized relative calendar periods. Ordered predicates require authoritative type evidence and approved metadata. Ranking, OR and broader expressions remain unresolved. The library entry point is interpret_query(); the demo enables it by default.

## Unsupported operations

Recognized write/admin verbs (including remove, grant, revoke, modify, change, and reset) stop at QIM_PRECHECK with no evidence obligations. Keyword scope checks are deliberately conservative and can over-reject some phrasing. They are not a complete security boundary: Month 4 must independently validate SQL and enforce PostgreSQL read-only permissions/timeouts.

## Verification

39 new unit regression cases plus the existing offline suite: 456 passed in both the working copy and Desktop checkout. Visible demo checks confirmed last-month and above-100 requests -> CLARIFY, canceled-status -> GENERATE with the equality filter preserved, and remove/grant -> REJECT. Existing 20 supported questions remain passing. Do not interpret these results as held-out language accuracy.

After the hybrid upgrade, the user reported 583 full PostgreSQL tests passing. The separate agent-run offline suite passed 566 tests. Independent semantic/gold-label review, held-out question evaluation and downstream SQL experiments remain separate requirements.

## Regression evaluation reuse

The previous 300-case synthetic development baseline is preserved. After fixes, rerun the frozen development scenario suite into a new output directory and retain the source/evidence hashes. Do not replace it silently or describe it as held-out. Progress/rule updates can change the decisions in later versions.
