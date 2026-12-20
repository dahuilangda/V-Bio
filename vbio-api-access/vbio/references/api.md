# API reference

The client wraps these gateway routes. Read this for a route, a status code or an error message the client reports. The Command Builder shows the same routes as `curl` commands.

## Authentication

Every route except `healthz` takes `X-API-Token: <project token>`. A token is bound to one project and has separate Submit, Cancel and Delete permissions; `project` reports the project and whether Submit is allowed. Task routes also take the project as the `project_id` query parameter.

| Status | Meaning | Next step |
| --- | --- | --- |
| `400` | The input was rejected. The response names the field or the `backend` and the reason. | Change the named input or engine. No task was created. |
| `401` | No `X-API-Token` header. | Set `VBIO_API_TOKEN`. |
| `403` | Unknown token, a missing permission (`does not allow submit`, `cancel`, `delete`), or a task outside the token's project (`Task not found in this project`). | Select an active token for the intended project with the needed permission. |
| `404` | `Task not found` or `Project not found`. | Check the IDs. A deleted task stays deleted. |
| `409` | The task has not finished, so its workspace cannot be exported yet. | Wait for `SUCCESS`. |
| `413` | Request body or upload too large. | Reduce the input. A workspace import is limited to 512 MiB. |
| `429` | The gateway is busy (`management runtime gateway busy`), or the daily submission quota is used up (`Daily quota exhausted`). | Retry later. A quota resets at midnight. |
| `503` | `Unable to verify access`, no online worker for a capability, or too many concurrent workspace transfers. | Check the gateway and cluster, then retry. |
| `504` | The gateway timed out waiting for the runtime. | Read the task again with `status` before retrying a submission. |

## Routes

| Route | Request | Response |
| --- | --- | --- |
| `GET /healthz` | None | Reachability of the gateway. No token. |
| `GET /project` | `project_id` | `project_id`, `workflow`, `backend`, `can_submit`. |
| `GET /capabilities` | `project_id` | `engines`: the active engines with `label`, `workflows`, `features`, `constraints` and the delivery modes. |
| `POST /ccd/resolve` | `project_id`; JSON `{backend, molecules}` | Residue definitions with `ccd`, `backbone` and `kind`. |
| `POST /predict` | multipart; Prediction, Peptide Design and Virtual Screening documents | `task_id`. |
| `POST /api/boltz2score` | multipart; Docking inputs | `task_id`. |
| `GET /status/<task_id>` | `project_id` | `state`, `info` with `message`, `status`, `exc_message`, `progress_percent`, `estimated_remaining_seconds`, `completed_at`. |
| `POST /status/batch` | `project_id`; JSON `{task_ids}` with at most 2000 IDs | `statuses`, one status document per task. A read that fails comes back as `UNKNOWN`. The whole batch is refused when one task is outside the token's project. |
| `GET /results/<task_id>` | `project_id` | Result ZIP. |
| `GET /results/<task_id>/view` | `project_id` | Result view ZIP holding `compact_metrics.json`. |
| `GET /results/<task_id>/screening` | `project_id` | Screening ranking as JSON. Virtual Screening tasks only. |
| `GET /tasks/<task_id>/workspace` | `project_id` | `.vbio` workspace of a finished task. |
| `POST /workspaces/import` | multipart `project_id` and `file` | The new task row: `id`, `task_id`, `workflow`, `name`, `backend`, `state`. |
| `DELETE /tasks/<task_id>` | `project_id`, `operation_mode` `cancel` or `delete` | The outcome of the action. |
| `GET /tasks/runtime_index` | `project_id` | Running and scheduled task IDs of the project. |

## Engines

`capabilities` lists the active engines by id. The same ids are the `backend` field values.

| id | Label | Note |
| --- | --- | --- |
| `boltz` | Boltz-2 | Pocket-guided docking. |
| `protenix` | Protenix | Blind docking. |
| `protenix2dock` | Protenix2Dock | Blind docking. |
| `alphafold3`, `mol1`, `esmfold2`, `esm3`, `rfd4`, `nesso` | as labelled | Prediction and design engines. |

`boltz2dock` and `mol1dock` are deprecated ids; a submission with them is rejected. For Docking, take the `backend` from the Command Builder of the selected mode, because engine `workflows` do not list `affinity`.
