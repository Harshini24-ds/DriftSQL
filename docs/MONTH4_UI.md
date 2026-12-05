# Month 4 local interface

From the activated project terminal, launch:

```powershell
python -B -m streamlit run apps/ui/app.py --server.port 8502
```

Open <http://127.0.0.1:8502>. The project config binds the development app to the local machine and disables usage telemetry. The current agent-started instance may already be running at that address.

An older process on 8501 retained validator v3 in memory and could not be stopped by the agent because Windows denied access. Use 8502 for the updated v4 correction path. Stop the server serving the selected port before starting a replacement. Restarting a server clears its in-memory password and pending clarification sessions; enter the password privately again.

The UI dependency has been installed in the current project virtual environment. For a fresh environment:

```powershell
python -m pip install -r requirements-ui.txt
```

Enter the PostgreSQL connection settings and password in the sidebar. An entered password uses those connection fields; an empty password uses a privately configured DRIFTSQL_TEST_DSN if present. The login defaults match the existing local demo. DRIFTSQL_ROLE selects the server-configured runtime role; its default is driftsql_olist_reader. No password or DSN is written to request artifacts.

Ask a supported question and press **Run question**. Examples:

- How many orders are recorded?
- What is the average order-item price?
- Show orders where order status is delivered
- Delete orders

The last example demonstrates early rejection. Row queries first ask for explicit output columns when they are not already selected. Choose the desired permitted columns and press **Continue request**. A revised complete question can resolve intent ambiguity. Every accepted answer returns through retrieval and EEVA; it cannot override source facts or permissions. The existing two-cycle/no-progress guard still applies.

The **Execute read-only SQL** checkbox controls whether a validated query fetches bounded rows. The results panel distinguishes evidence approval from later SQL/execution failure. Expand the diagnostic panels to see intent/R(q), evidence/EEVA states, join plan, SQL/repair diagnostics and trace IDs. Request artifacts are stored under experiments/results/month4_ui unless DRIFTSQL_TRACE_ROOT is configured. Continuation traces link to their parent and root; pending sessions are memory-only and expire after 30 minutes or when the controller session ends.

Complex questions can take several minutes per SQL call on the current CPU setup. The SQL HTTP timeout is configured at 300 seconds and remains bounded; QIM keeps its separate 90-second configured timeout. Stage progress remains visible while inference runs. A timeout is a failed model stage, not SQL validation approval or a database result. Changing widget values alone does not submit a query or call the model.

Terminal alternatives:

```powershell
python -B scripts/month4_query.py --question "Show orders where order status is delivered" --columns order_id order_status --execute --max-rows 5 --prompt-password
python -B scripts/month4_query.py --question "Show orders where order status is delivered" --interactive --execute --max-rows 5 --prompt-password
```

Native UI tests use Streamlit AppTest with explicit model/database fixtures. The agent-run offline suite passed 1,007 tests; the user reported 1,024 passed in the full suite including live PostgreSQL modules. These are engineering checks, not evaluation accuracy metrics. Saved live UI traces verify two- and three-table execution, explicit-column clarification through a fresh EEVA decision, and unsupported-precheck rejection. A separate live restricted-role evidence check verifies EEVA PERMISSION_DENIED without a SQL model call. Detailed evidence and current limits are in [MONTH4_HANDOFF.md](MONTH4_HANDOFF.md). An automated browser screenshot was unavailable in the agent environment. This is a local development/demo interface with trusted local identity configuration; hosted company authentication is separate deployment work.
