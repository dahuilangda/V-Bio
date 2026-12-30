# Project connection

Run the client on the machine hosting the assistant. In the V-Bio web app, open **API → Command Builder → Environment** and use the full gateway URL (including its path) for `VBIO_API_BASE`, the selected project for `VBIO_PROJECT_ID`, and a project-scoped `VBIO_API_TOKEN`. Submissions require the token's Submit permission; `cancel` and `delete` require its Cancel and Delete permissions.

## Where the client looks

Each command takes the connection from the first source below that holds one, and uses that source as a whole.

| Source | Used when |
| --- | --- |
| `--connection-stdin` before the command, with a JSON object of the three variables | it is given |
| The environment variables | any of the three is set, even when another is missing |
| The saved connection: `~/.vbio/connection.json`, or the path in `VBIO_CONNECTION_FILE` | the environment holds none of them |

A gateway address and a token from different sources could belong to different projects, so sources are never mixed. A preview reports what the chosen source lacks under `missing_environment`.

## Configure the connection

- **When the assistant process inherits an environment**, start it with the three variables set, using the user's private credential input or launch environment. In Bash, `read -rsp 'V-Bio token: ' VBIO_API_TOKEN` followed by `export VBIO_API_TOKEN` sets the token without echoing it or entering its value in shell history. An agent session may need a restart after its launch environment changes.
- **When every command starts a fresh shell**, an `export` in one call does not reach the next. Do not repeat the token in each command. Save the connection once instead.
- **To save the connection**, ask the user to run `python3 <skill>/scripts/vbio.py connection save` in their own terminal: it asks for the three settings and hides the token. When the user has already given the settings in the conversation and agrees to keep them in a file on this machine, pass the JSON object on standard input: `python3 <skill>/scripts/vbio.py connection save < connection.json`. The file is readable by its owner alone, and `connection clear` removes it.

For one command whose secret input can be injected into standard input, `python3 <skill-dir>/scripts/vbio.py --connection-stdin <operation>` reads the JSON object for that command alone.

Never print the token to diagnose connectivity.

## Credentials pasted into the conversation

When the user pastes the gateway URL, the project ID and the token in a message, treat them as connection settings, not as text to repeat. Keep the token out of replies, tables and logs. A saved connection spares the user from repeating it in every session: ask once whether to save it on this machine, then save it. Until the answer is yes, pass it per command with `--connection-stdin`.

## Network routing

The client connects directly to localhost, loopback addresses and private IPv4 literals. Other gateway URLs retain curl's proxy settings. Use HTTPS for remote gateways. If your shell inherits a different project's settings, use `--connection-stdin` for the current command.

## When the client does not start

A missing standard-library module, or `sqlite3` failing with `undefined symbol`, means the interpreter is broken, not the manifest. A conda Python whose `sqlite3` extension is linked against an older system library fails this way. Run the client with another Python 3.8+ on the machine, such as `/usr/bin/python3`; the client needs only the standard library. Do not change the user's environments.

## Bash setup

```bash
export VBIO_API_BASE='<full gateway URL including path>'
export VBIO_PROJECT_ID='<project ID>'
read -rsp 'V-Bio token: ' VBIO_API_TOKEN
export VBIO_API_TOKEN
```

For the first preview with missing settings, show only the affected variable names and command lines. For later edits to that same unconnected draft, use a short status reminder. Repeat setup commands if the missing settings change, the user asks how to configure them, or submission is blocked and the commands have not been shown in the current context. For a project change, verify the intended project and use a token scoped to it. Never execute pasted shell text.

## Diagnose connection and permission issues

- Missing variables are a local setup issue. A passing preview with all three variables present establishes only that values were supplied.
- HTTP 401 means no token reached the gateway; HTTP 403 means an unknown token, a task outside the token's project, or a missing permission. Have the user check the selected project, the token's permissions and whether it is still active. For a submission permission error, check **Submit** in the project's Token Registry. A token usable for project reads may lack permission to submit.
- For a network failure, check whether the machine running the assistant can reach the full gateway URL. Use HTTPS for external gateways; plain HTTP is accepted for `localhost` and private IPv4 addresses only. After a network failure during submission, read the task again with `status <task_id>` before retrying. The client keeps every accepted task ID, and the V-Bio project Tasks page lists the rest.

## Check the project before submission

Run `project` with the configured connection. This read-only request returns the project ID, workflow, configured backend, and whether the token allows submissions. Compare the returned project and workflow with the user's intent. Docking and Affinity refer to the same project workflow. A project match does not establish support for every method or input combination.

- If the token is rejected, ask the user to select an active token bound to the intended project and update the execution environment.
- If the token belongs to a project with the wrong workflow, name the project workflow and the required workflow. Keep the draft and guide the user to choose a matching project in V-Bio and configure its project ID and token. Do not change the requested workflow to match the token.
- If the project matches but `can_submit` is false, ask for a token with Submit permission for that project. Read actions can still be available.
- If the read fails with `Task not found in this project`, the task belongs to another project than the token. Switch to that project's connection or ask the user to confirm the task ID.
- If the read-only route is unavailable on an older deployment, use the project workflow shown in the web UI and the Token Registry or Command Builder's **Project (from token)**. Ask only for missing non-secret details. Do not use a trial submission to verify access.
