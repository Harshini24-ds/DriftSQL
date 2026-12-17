# DriftSQL implementation ownership

The user confirmed on December 3, 2026 that they will implement all remaining components. Month 4 is therefore executed by one implementer across contracts, joins, generation, validation, correction, execution, UI and tests. The historical Member 1/Member 2 split below does not create a dependency on another implementer. Independent review remains separate from self-verification.

The original task allocation follows Production Implementation Blueprint Section 59.6 and Master Blueprint Section 46. It is retained below as planning history; this operational ownership update does not alter the blueprint's technical requirements or make a statement about paper authorship.

| Area | Primary owner | Shared review |
|---|---|---|
| PostgreSQL, schema and migrations | Member 1 | Member 2 reviews data semantics |
| Evidence repository, metadata and glossary | Member 1 | Both approve contracts and definitions |
| QIM and AASE | Member 2 | Member 1 reviews R(q) schema needs |
| Retrieval, MAL and SDARE | Member 2 | Member 1 reviews authoritative sources |
| EEVA hard rules and decision engine | Member 1 | Both review labels and errors |
| Conflict detection and clarification | Member 2 | Both review recovery behavior |
| Join reasoning and LLM gateway | Member 2 | Member 1 reviews SQL safety interfaces |
| SQL validation, SFO and executor | Member 1 | Member 2 reviews generated cases |
| Experiments, graphs and UI | Member 2 | Both own B5/B6 and results |
| Paper, report, demo and viva | Shared | Both explain the complete system |

Month 3 implementation is integrated locally into `develop`. The hybrid upgrade passed 583 full local PostgreSQL tests, as reported by the user; the separate agent-run offline suite passed 566 tests. Review and publication remain pending. Month 4 starts from the verified local Month 3 checkpoint with the ownership above; the user chose to push after Month 4. Changes to this allocation require both members to update the task board, as specified by Section 59.6.

The subsequent hybrid QIM upgrade is Member 2 work with Member 1 reviewing schema/evidence boundaries. Its 566-test offline result is supplemented by the user-reported full 583-test PostgreSQL result.
