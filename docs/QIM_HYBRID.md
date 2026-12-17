# Hybrid query interpretation

QIM now combines a bounded parser with a real local language model. Stable supported requests use the parser. Unresolved wording receives at most one structured model call, followed by schema, type, literal and completeness checks. The result enters the existing obligation, retrieval and EEVA pipeline. The model supplies an interpretation; server code supplies identity, policy and evidence authority.

## Provider and model

The provider is Ollama at `http://127.0.0.1:11434`. The selected model is the already-installed `qwen3:4b-instruct`, pinned by its full digest in `src/query_intelligence/hybrid_config.json`. This implementation uses Ollama's [schema-guided structured outputs](https://docs.ollama.com/capabilities/structured-outputs) through its [chat API](https://docs.ollama.com/api/chat). It uses the standard Python HTTP client and the project's existing Pydantic dependency.

No model download, hosted API or API key is required for this local setup. Model requests contain the question, reference date, canonical schema and approved glossary entries. The transport accepts loopback HTTP origins, disables external proxies and refuses redirects. It does not send database rows, credentials, gold labels or paper datasets to the model.

## Run it

From the activated project environment:

```powershell
ollama list
python scripts/month3_demo.py --interactive
python scripts/month3_demo.py --question "What is the average order-item price above 100?"
python scripts/month3_demo.py --question "How many orders were placed last month?" --reference-date 2026-12-02
```

The demo now enables hybrid interpretation by default. `--deterministic` runs the bounded parser alone. `--model` and `--model-digest` allow an explicit development override of the pinned configuration. Keep model/configuration changes versioned and freeze them before held-out evaluation.

Catalog and permission checks in this demo remain simulated. QIM inference calls the actual local model; evidence validation, conflict detection and recovery use the actual project modules. GENERATE approves evidence. SQL generation and database results remain Month 4 work.

## Interpretation and evidence checks

- Recognized write/admin requests stop at QIM_PRECHECK before any model call. Ranking, distinctness and other details outside this intent contract remain unresolved.
- Model output has a closed JSON schema. It cannot supply identity, SQL, permissions, authority levels, evidence states or decisions. Table/field choices are constrained to the saved catalog and checked again after decoding.
- Literal values must occur in the quoted question text. Existing positive status filters must survive a rewrite. Numeric operator mismatches, lost numeric literals, unrepresented condition tails and unsupported compound details remain blocked or unresolved.
- A unique explicit field/owner phrase can normalize a conflicting model field. For example, an explicit customer-city equality can bind the canonical customer-city column and add its owning table. Actual relationship obligations still go through retrieval and EEVA.
- Calendar arithmetic runs in server code. Supported periods are today, yesterday, this/last month, this/last year and an explicit ISO date. Model-generated duplicate date bounds are replaced by the canonical period, never trusted as arithmetic.
- The default demo reference date remains November 7, 2026. `--reference-date` sets it explicitly. API callers can supply the trusted request time and server calendar timezone; both are traced. Database date semantics still need approved metadata.
- Ordered numeric/date predicates require current schema type evidence, permissions and approved field metadata. A threshold such as 100 need not exist among sampled values. Equality/inequality literals still require approved VALUE evidence under the current policy.
- Ambiguous location wording requires clarification. Model ambiguity retains only the known partial intent; tentative model predicates are not promoted. Undefined business metrics such as revenue require approved meaning. An intent with no bound obligations clarifies at QIM_INTERPRETATION before retrieval.
- Provider failure, timeout, malformed JSON or invalid schema binding retains the unresolved parser result. No retry loop, query generation or execution is authorized by these failures.

`interpret_query(request, model=OllamaInterpreter.from_config())` is the library entry point. Pass its intent to `analyze_query_intent()` and the ordinary retrieval/EEVA flow; handle precheck rejection and unbound intent before calling EEVA. `build_query_intent()` remains a network-free parser for deterministic testing and fallback.

## Validation and current limits

The current offline test suite passed 566 tests, including provider-failure boundaries, schema/type checks, calendar normalization, preserved conditions and integration with the actual EEVA controller. These tests use fixture model responses to exercise failure cases; they are separate from live model checks. The user then reported 583 tests passing in the full local PostgreSQL suite for this upgrade.

Real Ollama development calls parsed a numeric threshold, a new count paraphrase and a customer-ID condition. Server normalization produced correct calendar boundaries and a canonical customer-city predicate. EEVA still clarified when the approved catalog lacked required date metadata or literal value evidence. Ambiguous locations and undefined revenue also clarified. Delete stopped before model inference. Raw responses, including early failed proposals, were retained separately under the local output artifacts.

The small local model made field and date mistakes and sometimes requested unnecessary clarification. Validation corrects only uniquely supported forms and otherwise preserves uncertainty. It is not a proof that all natural-language meaning was captured. Local calls in the development checks took roughly 7-38 seconds; the fast parser path avoids those calls for already supported questions. These development examples are not a held-out accuracy benchmark or measurements of SQL correctness.

General OR, ranking, multiple independent aggregations, arbitrary date expressions, advanced joins and business formulas remain limited. Missing approved metadata/value evidence is preserved rather than filled with model guesses. Independent semantic annotation and held-out evaluation remain necessary. Paper benchmarks and historical percentages are unchanged.
