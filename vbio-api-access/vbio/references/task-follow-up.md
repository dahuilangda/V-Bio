# Task follow-up

The client reads tasks through `GET /status/<task_id>`, `POST /status/batch` and the result routes listed in the [API reference](api.md). A failed submission can be ambiguous after a timeout or connection drop. Read the task again with `status <task_id>` before sending another POST. The client keeps every accepted task ID. Jobs outside its records are listed on the project's Tasks page in the web app, which an API token cannot read.

### Browser link

The frontend route is `<V-Bio web base>/projects/<project_id>/tasks`. Use the web address from a user-supplied V-Bio link or a verified deployment setting. Preserve the configured web base path and URL-encode the project ID. The API Access gateway can live on a different origin, so an API base alone does not establish a browser URL. If the web address is unknown, give the project name or ID, the task ID, and instructions to open the project's **Tasks** page. Link to the task list and tell the user which task ID to locate. Keep credentials out of every link.

### Track and download each task

Run the client from the user's current working directory. The client keeps a local record in `.vbio/tasks.sqlite3` scoped by gateway, project and task ID. It stores the submitted job name, last observed state and time, and any downloaded ZIP path. It does not store the project token. `tasks` lists these records offline, including whether a saved path still exists. Use the project Tasks page for jobs outside the local history. To refresh, pass the task IDs to `status`; several IDs are read in one request. When asked about several jobs, refresh those jobs and report one row per task with the name or ID, status, time estimate if available, and result path. Clearly label older observations when no fresh check was possible.

Use the server's top-level `state`. `PENDING` is waiting. `STARTED` and `PROGRESS` are running. `SUCCESS`, `FAILURE`, and `REVOKED` are terminal. Only `SUCCESS` triggers automatic download. Use `info.message`, `info.status` or `info.exc_message` for the stage or reason. Use `info.estimated_remaining_seconds` when available and report it as V-Bio's estimate. Without it, say when the task was submitted if recorded, and show any available stage or progress. Percent complete alone cannot predict time remaining.

After showing the user the submission receipt, run `wait <task_id> [output.zip]` for each task the user wants followed. It checks every 15 seconds by default and saves the ZIP when available. It retries a missing archive after success and transient read errors within its wait budget. The default budget is 15 minutes per invocation. `wait` exits with `3` when the task ends in `FAILURE` or `REVOKED` and with `4` when the budget runs out. Continue waiting on the same task when requested and the session permits, or report the last state and how to resume. A wait ending, a network error, or an archive still publishing does not change the server's task state. Never resubmit in order to resume a read.

The default destination is `vbio-results/vbio-<task_id>.zip` in the current working directory. Use the user's destination if provided. Report success and download as separate facts. Give one saved file link per task, and preserve any existing file. For a remote session, offer a downloadable artifact link when the harness supports it. Keep drafts under `.vbio/drafts/` and leave original inputs intact. In a later session, use `tasks` to recover the IDs and paths, then obtain the original connection if a fresh read is needed.

### Read a failure

`FAILURE` and `REVOKED` are terminal. `info.message`, `info.status` and `info.exc_message` carry the end of the worker log, so the last line is often a repeat of the error or an unrelated progress line.

1. Find the first line that names an exception, not the last. Quote that line and the stage it ran in.
2. Name the layer that failed. A rejection without a task ID came from the submission and names the field. A peptide design delegates: a failure in generation points at the proposer, a failure in one candidate points at its scoring task.
3. Separate the cause from what the log shows on the way. A request that fails at `INFO` level and is then skipped did not stop the task, when a later line names the input.
4. A message such as `MSA 搜索超时` or `MSA generation was incomplete` names the alignment step, which runs before any candidate is scored. The proposer is not at fault. When the receptor structure is uploaded, resubmit with `use_msa_server: false` and `msa_mode: none`; otherwise ask the operator about the MSA server. A request that follows a timed-out alignment of the same sequence can wait on the earlier search, so changing the search mode alone may not be enough.
5. `ESM3 worker 容器无法访问 GPU 设备`, or every ESM3 candidate failing with `No CUDA GPUs are available`, names the ESM3 worker of the deployment, not the request. It lost its GPU when the Docker daemon on the host restarted. Ask the operator to run `bash backend/run.sh restart esm3`, then resubmit. The same goes for `标准 CCD components.cif 不存在`: the worker container cannot see the dictionary, and the operator mounts it.
6. Correct the cause or explain it to the user, then submit a new task. A failed task is not resumed.

## Cancel or delete a task

`cancel <task_id> --yes` stops a running task and needs the token's Cancel permission. `delete <task_id> --yes` removes a finished task together with its results and needs the Delete permission. Both act on the user's data: confirm the task ID and the action with the user before passing `--yes`. A cancelled task ends as `REVOKED` or `FAILURE`. A deleted task cannot be read again; the client marks its record `DELETED`.

## Import a workspace

`import <archive.vbio>` uploads a `.vbio` workspace into the configured project and needs Submit permission. The project's workflow must match the archive's `workflow`, the archived task must have ended in `SUCCESS`, and the archive may be at most 512 MiB. The client checks the last two before any network call. Report the new `task_id` and row `id`.

## Workspace statistics

`stats` summarizes every task recorded in this working directory as a terminal report: state counts, per-workflow and per-backend success rates, durations of successful jobs, submission activity over the recent days, and the most frequent failure reasons. It reads the local records and performs no network request; `--refresh` re-reads the non-terminal tasks from the gateway first and needs the configured connection.

Use it when the user asks for an overview, a success rate, a trend, or recurring problems rather than about one task. Report the numbers as this working directory's records, not as the project's full history; the project Tasks page stays the source for every task. A stale record can be refreshed with `status <task_id>` before the next report. The report never resubmits or cancels anything.

## Match the requested action

- For a status check, use `status <task_id>` and report the current state.
- For monitoring, use `wait <task_id>` (`--format vbio` for a re-openable `.vbio` workspace) when download is wanted. When the user wants only to wait, poll status and stop at a terminal state.
- For downloads limited to completed jobs, check status and call `results <task_id> [output.zip]` for raw engine outputs, or `workspace <task_id> [output.vbio]` (equivalent to `results <task_id> --format vbio`) for a portable `.vbio` workspace.
- To upload a `.vbio` workspace into the configured project, run `import <archive.vbio>` and report the newly assigned `task_id` and row `id`.
- To stop or remove a task, run `cancel` or `delete` with `--yes` after the user confirms.
- After a new submission, default to monitoring and downloading unless the user gives different instructions.

Report a task ID and a known task-list link in the submission receipt. For a single status check, give the state and any available stage, estimate, or failure reason. If the archive is still publishing, report computation success and archive availability separately. For multiple tasks, use a table with one row per task. Offer the next action only when there is a decision or blocker.

## Interpret prediction results

For a result summary, inspect the full ZIP for structures and engine outputs. Use `metrics <task_id>` to read the compact metrics from the V-Bio result view when available. That view can expose server-computed values absent from the raw model JSON. A missing metrics block means the view did not provide it. When the route is unavailable, use the downloaded artifacts and the V-Bio result page.

- Lead with the top-ranked structure and a link or archive member path. Rank samples using the engine's ranking metric and match each structure to the metrics for the same seed and sample. Count actual structure files and distinguish them from confidence and auxiliary files.
- Report confidence relevant to the task. For a monomer, use available local and global confidence measures. SC, ipSAE, and interchain ipTM are not applicable when the input has no interface. Do not interpret placeholder zeros as failed confidence.
- For applicable complexes, look for `interface_sc` (shape complementarity) and `pair_ipsae` or the related directional ipSAE fields. Report the evaluated interface and direction when available. Use the server-computed values for the selected result and avoid attaching them to every sample. Distinguish a missing value from zero and from a metric that does not apply.
- A cyclic chain that the platform completed into one molecule is reported as a single entity. Its per-residue confidence is the mean over the atoms of each residue; judge the ring from the structure, where its first and last residues are bonded.
- Summarize only the fields that help the user interpret the outcome. Use a Markdown table when comparing samples. Present confidence and interface geometry as computational measures. Similar confidence values alone do not establish structural agreement or experimental accuracy.

### Peptide candidate properties

The Permeability checkbox uses the existing `peptideOralDelivery` option. Read `permeability_score` (also emitted as `oral_score`). For `permeability_version = 2`, S = clip(0.5 + (min(L − K/2, 5 − L) − P/4)/H, 0, 1). L is RDKit Crippen cLogP, K counts all RDKit rings, H counts heavy atoms and P counts nitrogen and oxygen atoms excluding peptide amide nitrogens without hydrogen. Use the assembled molecule including modifications and linker. The empirical coefficients were selected on development data including ChEMBL. The rank can reverse within a series and lacks independent validation.

For `permeability_version = 1`, with P adjusted polar atoms, C adjusted carbons and A aromatic rings, use C* = min(C, P × 0.786 / 0.214) and S = C* / (C* + P + A). This exploratory ranking performed poorly on independent scaffolds. Do not infer experimental permeability from it. The index has no concentration or permeability units. Historical results without the version use the legacy backbone and length score. Keep versions separate.

For cyclic or bicyclic ESM3 designs, `peptideSolubility` and `peptideOralDelivery` are independent booleans. The selected properties join binding in `pareto_objectives`. With neither selected, default ranking applies. With either selected, `pareto_rank = 1` marks the first non-dominated front. Read `solubility_basis` with `solubility_value`. Maximize `solubility_um_ph74` using median µM across document–assay pairs shared by all candidates at pH 7.4, after taking the median of repeats. Otherwise minimize `carbon_polar_ratio` (C/P) for the entire pool. The ratio has no concentration units. Older runs may include `pareto_third_objective` and `pareto_third_value` with a capped polar fraction instead.

Read optional `composition.version = 1` from each candidate. Keep `balance.polar_fraction` as a composition descriptor on a 0–1 scale. This is the adjusted N and O count divided by the sum of that count and the adjusted carbon count. Exclude non-donor peptide amide nitrogens and peptide carbonyl carbons. For older results use `balance.index / (100 + balance.index)`. This composition descriptor has no validated target range.

For unmeasured structures, Solubility is an exploratory band. With adjusted carbon count C and polar count P, C/P below 3 indicates High, above 3.25 indicates Low and both boundaries are Medium. Do not convert these bands to concentrations. Missing composition gives no band.

For `composition.solubility.status = measured`, report each observation with `um` (µM), `ph`, `assay` and `document`. For `reference`, identify the source, pH, sample size and `q25_um` to `q75_um` as the middle half of a comparison group. Never assign its median or interval to the candidate. Treat other statuses and missing fields as unknown. Preserve these distinctions in exports. The reference data are adapted from [ChEMBL 37](https://www.ebi.ac.uk/chembl/) under [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/).
