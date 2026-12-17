# Month 5 draft corpus and annotation review

This is an offline authoring packet, not an evaluated or approved benchmark. It follows the minimum blueprint tier: 60 proposed base questions and 300 evidence variants. It does not replace the earlier paper/development cases under `evaluations/month3/`. No production evidence store, permission policy or runtime module is changed by the authoring tool.

From the activated project terminal:

```powershell
python -B scripts/month5_review.py audit
```

The packet is in `datasets/month5/olist_challenge_draft_v1/`:

- `base_questions.json`: questions, explicit intended semantics, proposed Gold R(q), reference SQL, equivalence proposals and candidate similarities to exposed development questions.
- `cases.jsonl`: 300 runtime question inputs, controlled scenario specifications and separate draft annotations. Runtime inputs contain no gold decision, structured oracle intent, reference SQL, condition or scenario.
- `scenario_profiles.json`: written facts, proposed policy decisions, reason subsets and recovery expectations for 28 profiles. These specifications still need a controlled materializer and source-registry fidelity checks. They are not mocked pipeline outputs.
- `blind_review.json`: blank independent decision/obligation/SQL/recovery fields. It contains questions and scenario facts, without author class labels, SQL proposals or any predictions. Review these first, then reconcile with author proposals.
- `manifest.json`, `checksums.json`, `audit.json`: scope, source hashes and structural checks. A passing structural audit never approves annotations or reports accuracy.

The condition counts are 38 each for clean, missing, stale and ambiguous; 37 each for conflicting, relationship-change, permission-denied and combined. Each question has five variants, so not every question covers all eight conditions. Corpus size is not held-out size. No split is assigned or frozen yet.

The cases include defects outside required evidence, equivalent duplicates, applicable versus future versions, unequal/equal authority disagreements, irrelevant versus required permission denials, removed versus refreshable relationships, and successful, failed, unchanged, unanswered and exhausted recovery episodes. Single-table questions receive only irrelevant relationship changes. No required relationship is invented solely to make those cases fail.

## Review before predictions

1. Review question meaning against the actual Olist schema and DATA-003 strict relationships. Check row grain, INNER join inclusion, grouping, NULLs, units and the distinction between item price, freight and payment-row value. Currency and revenue definitions remain unverified and are not inferred.
2. Write independent Gold R(q) and reference SQL from that meaning. One Gold R(q) belongs to each base question. The draft authoring checklist is separate from the runtime obligation builder. Validate reference SQL on the frozen database later; parsing and schema resolution alone do not establish a correct answer.
3. Read each scenario's facts and define the initial EEVA decision before seeing predictions. The proposed policy rules are: G1 all mandatory evidence passes; C1 retrievable missing evidence; C2 source-specific refreshable staleness; C3 resolvable ambiguity; C4 approved conflict/mixed recovery; R1 confirmed critical absence; R2 unresolved critical conflict; R3 active required permission denial. These are author interpretations of the blueprints, subject to review. The system's observed decision is never an annotation source.
4. Review the exact expected conflict facts, permission facts and reason sets. The current reason annotations are proposed required subsets, not complete reason sets. Exact-set reason accuracy is unavailable until those sets are independently completed. Permission scenarios are controlled proposed environment conditions, not evidence that a live role has changed.
5. Review whether each recovery action is actually approved and what source/user response becomes available. A user cannot assert a schema, unit, relationship, provenance or permission fact. An unanswered request stays unresolved; no-progress and the two-cycle bound must be recorded separately. An initial CLARIFY is not a recovery success.
6. Merge semantic families and flag overlap with all exposed development material. The three nearest old questions are screening aids, not proof of novelty. Changed wording, aggregate or dimension alone does not establish independent unseen data. If merging reduces the corpus below the minimum tier, add reviewed questions rather than splitting related variants across partitions.
7. Record the actual reviewer name, date, annotation version, disagreements and resolution. Freeze the final family-grouped split and metric/error policy before predictions. The tool deliberately leaves every review PENDING, labels DRAFT and splits UNASSIGNED. Do not set APPROVED merely to pass a gate.

Production Blueprint Section 59 controls the same INITIAL B5/B6 snapshot, offline Gold R(q), scope precheck, clarification authority and source-specific currentness. The Master Blueprint defines FAR as unreliable evidence predicted GENERATE divided by unreliable evidence, and FRR as reliable evidence predicted CLARIFY/REJECT divided by reliable evidence. Missing predictions, partial results, zero denominators and correlated question variants must be handled explicitly in the frozen scoring protocol.

## Remaining implementation

The controlled condition materializer, resumable batch runner and full reference-result comparison remain to be implemented. The offline recorded-outcome scorer is implemented and tested, but it refuses this draft until actual annotation review, scenario fidelity review and split/protocol freeze are documented. See [MONTH5_METRICS.md](MONTH5_METRICS.md). Scenario inputs must be applied before the shared B5/B6 fork using experiment-only sources, with a trusted registry independent of retrieved payloads. The driver must never use gold labels or reference SQL to construct runtime intents, fix predictions or fabricate recovery responses. Both modes retain common access filtering and downstream live SQL controls.

Full result equivalence needs the same frozen database state, complete untruncated results, a multiset policy and reviewed numeric handling. A matching preview is not execution accuracy. No model calls, SQL execution, evaluation scores or historical-paper reproduction is performed by preparing/auditing this packet.

To author a new version without overwriting reviewed work:

```powershell
python -B scripts/month5_review.py prepare --directory datasets/month5/another_draft_directory
```

Keep earlier versions and review history. The prepare command refuses an existing directory.
