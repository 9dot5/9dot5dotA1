# Ansible

**Owner:** Rui Silva (`9dot5`) · **Status:** Proposed · **Review by:** 2027-01-25
**Decisions:** [ADR-0025](../adr/ADR-0025-host-configuration-ansible.md) (pull model), [ADR-0035](../adr/ADR-0035-alentejo-monitoring-stack.md) (monitoring stack)

Host configuration for owner-controlled hosts. Each host applies its own configuration: a runner container on the host clones this repository and runs `ansible-playbook` against the host's Podman. No host connects to another to configure it.

**Applied on PC Alentejo on 2026-10-25** (first run, break-glass under ADR-0039): ok=20, changed=12, failed=0. All four services are up on `127.0.0.1`. ADR-0025 and ADR-0035 are accepted and the Phase 00 exception is recorded. The memory limits in `roles/monitoring/defaults/main.yml` come from the measurement made on that run (ADR-0035 decision 7).

## Layout

| Path | Purpose |
|---|---|
| `runner/Containerfile` | The control node: Python, `ansible-core` and `containers.podman`, pinned. It drives the host's Podman through the mounted socket |
| `bootstrap/run-ansible-pull.ps1` | Run on the host by the owner. Creates folders and passwords, builds the runner, applies `site.yml` |
| `inventory/hosts.yml` | Host names only, no addresses (the repository is public) |
| `site.yml` | Which roles run on which host |
| `roles/monitoring/` | Elasticsearch, Kibana, Prometheus and Grafana as Podman containers |
| `roles/aigw/` | The aigw AI model gateway as one Podman container ([ADR-0045](../adr/ADR-0045-ai-model-gateway.md) decision 7) |
| `roles/agent_docs/` | Agent instruction files and machine documentation from a private manifest ([ADR-0048](../adr/ADR-0048-agent-instruction-files.md), Proposed) |
| `requirements.yml` | Pinned collections, the same versions as the runner |

## Run on PC Alentejo (owner)

1. Podman is installed and its machine is running (`podman machine start`). Give the machine enough memory for the stack; the defaults in `roles/monitoring/defaults/main.yml` need about 4 GB.
2. Optional, for Windows host metrics: install `windows_exporter` on Windows (port 9182). It is outside Podman, so Ansible does not install it yet.
3. From a clone of this repository, in PowerShell:

   ```powershell
   powershell -ExecutionPolicy Bypass -File ansible\bootstrap\run-ansible-pull.ps1
   ```

4. Record the session in the break-glass register (ADR-0033). Later runs are the same command; a schedule comes with the next change.

## What the monitoring role does

- Creates the `monitoring` network and volumes for the data.
- Loads the three passwords from `C:\ProgramData\9dot5dotA1\monitoring-secrets` into Podman secrets.
- Runs Elasticsearch with security on, then sets the `kibana_system` password, creates the `agent_audit_writer` role (create documents in `agent-audit*` only) and issues one ingest key for the agent audit hook, stored as `audit-sink.token` beside the passwords.
- Runs Kibana, Prometheus (scraping itself and `windows_exporter`) and Grafana (Prometheus only, no audit data, ADR-0035 decision 4).
- Publishes every port on `127.0.0.1` only.

## What the aigw role does

- Runs one container, `aigw`: read-only root filesystem, all capabilities dropped, `no-new-privileges`, 256 MB, restart `unless-stopped`, with the image's own health check.
- Publishes TCP 4000. Reachability from Tailscale is outside Podman: the Windows firewall rule and the port proxy on the Tailscale address are in the aigw repository (`scripts/`), and the owner runs them elevated (ADR-0025 decision 3).
- Mounts the consumer config and the provider keys file read-only. It checks that they exist and never reads them. Their paths and the Ollama address are variables with no default, because the repository is public. The bootstrap script takes them as `-AigwConfig`, `-AigwSecrets` and `-AigwOllamaUrl`.
- Waits until the container reports `healthy`.

Apply only this role (a plain run applies only monitoring): `run-ansible-pull.ps1 -Tags aigw -AigwConfig <aigw.yaml> -AigwSecrets <secrets.env> -AigwOllamaUrl <url>`.

**Cut-over from the prototype.** The container started by hand with `podman compose` (project `aigw`) holds port 4000. Stop it first with `podman compose down` in the aigw repository, then apply the role. The image is `ghcr.io/9dot5/ai-gateway`, pinned by digest (v0.1.0); the host must be logged in with `podman login ghcr.io` using a token with `read:packages`. SERVICE_CATALOG stays "Production (planned)" until the role has been applied.

## What the agent_docs role does

Agent instruction files and machine documentation on PC Alentejo come from a manifest. The manifest is a private YAML file kept outside this repository, because the repository is public and the paths in it hold the owner's account name.

- Two kinds of entry. Whole files: one source, several destinations. Edits: exact literal replacements in existing files, with an expected count.
- Only `.md` files, and only under the folders named with `-AgentDocsRoots`. Other paths are refused.
- The manifest's own folder is mounted read-only and is never a target: the role does not change its sources.
- All or nothing: the whole manifest is read and checked before any write. One stale edit refuses the manifest and changes no file.
- Idempotent. An edit whose new text is already present changes nothing. If neither the old nor the new text is found, or the new text is found fewer times than the expected count, the run stops. The changes of one entry must also hold together: if a later change undoes an earlier one, the manifest is refused before anything is written.
- An edit keeps the line endings and the byte-order mark of the file it changes, and refuses a file with mixed line endings. A whole file is written exactly as its source, in UTF-8 without a byte-order mark and with the entry's `eol` (LF by default), whatever the destination held before.
- Content is not templated: `{{ }}` in the manifest is literal text. A key written twice in the manifest is refused, so an entry cannot be dropped silently.
- Writes are in place, with no permission change, rename or temporary file. The Windows folders reach the runner through a 9p mount that refuses permission changes (measured on PC Alentejo) and mounts folders only, not single files.
- Runs on its own, in two containers. The first has the network and no folder of the host: it only clones the branch. The second runs the play with the folders mounted and **no network**, so nothing that a branch runs can send their content anywhere. Neither has the Podman socket, the monitoring network or the secrets folder. `agent_docs` cannot be combined with other roles in one run.
- `-Check` mounts the folders read-only, writes nothing and prints the diff.

A manifest with placeholders for the owner's paths:

```yaml
version: 1
files:
  - src: rules.md                      # relative to the manifest's folder
    dest:
      - C:\Users\<account>\.claude\CLAUDE.md
edits:
  - paths:
      - C:\Users\<account>\docs\notes.md
    changes:
      - find: "Old sentence."
        replace: "New sentence."
        count: 1
```

Check first, then apply (the same command without `-Check`):

```powershell
powershell -ExecutionPolicy Bypass -File ansible\bootstrap\run-ansible-pull.ps1 -Tags agent_docs -AgentDocsManifest C:\Users\<account>\kb\manifest.yml -AgentDocsRoots C:\Users\<account>\.claude,C:\Users\<account>\docs -Check
```

Name the narrowest folders that hold the targets: the runner can write only under them, and with `-Check` it cannot write at all.

To check a branch before it is merged, add `-Branch <branch>` (ADR-0025 decision 6). An apply reads `main`: without `-Check` the script refuses another branch (ADR-0048 decision 7).

**Rollback.** Reverting a commit in this repository does not restore a document, because the content comes from the manifest. Before each change, the role copies the original to `C:\ProgramData\9dot5dotA1\agent-docs\backups\<UTC time>\` and writes a `changes.txt` list of the created and changed files in the same folder. A created file has no original, so it appears only in the list. To roll back, copy the originals back from that folder, or use git for files tracked in another repository. ADR-0025 decision 7 asks roles that cannot be reverted by a commit to say so; this one cannot.

## Known limits of this version

| Limit | Why | Next step |
|---|---|---|
| No TLS on Elasticsearch, Kibana or Grafana | Ports are loopback only; TLS comes with the reverse proxy | ADR-0013 reverse proxy |
| Grafana is not yet reachable from Sigma (flow F-10) | Needs the overlay listener and TLS | Same as above |
| Agents on Legion cannot ship audit records to this Elasticsearch yet | That needs flow F-11 over TLS; the ingest key must not travel in clear (R-07) | Same as above |
| No Windows host metrics | Confirmed on the first run (2026-10-25): `host.containers.internal` resolves to the Podman network gateway inside the WSL VM, not to Windows, and `windows_exporter` is not installed | Install `windows_exporter`, then point `monitoring_prometheus_windows_exporter_target` at the Windows host as the WSL VM sees it |
| No audit retention policy (12 months, ADR-0017) | Needs an index lifecycle with rollover | Follow-up in the role |
| No scheduled runs | First run is manual | Windows Task Scheduler entry, in a later change |
| Memory limits are from one idle measurement | Measured on PC Alentejo on 2026-10-25, with no audit traffic yet | Measure again under load and adjust |
| Paths with spaces or commas cannot be given to `-AgentDocsManifest` or `-AgentDocsRoots` | The values reach Ansible as `key=value` extra variables, which cannot carry them | Targets inside the manifest may contain spaces; move the manifest or the folder if needed |
| Files tracked in other repositories are changed in the working tree only | The role writes files on the host and does not commit them | Commit on a branch and open the pull request as a separate step |

## Checks

Every pull request runs `ansible-lint` and `ansible-playbook --syntax-check` in CI (`.github/workflows/checks.yml`). CI also runs the agent_docs role's unit tests and a test playbook (check mode, apply, idempotence, refusals).
