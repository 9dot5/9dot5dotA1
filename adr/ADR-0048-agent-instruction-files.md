# ADR-0048: Agent instruction files and machine documentation applied with Ansible

- **Status:** Proposed
- **Date:** 2026-12-21
- **Deciders:** Rui Silva (`9dot5`)
- **Review by:** 2027-03-21
- **Related:** ADR-0001, ADR-0008, ADR-0010, ADR-0025, ADR-0033, ADR-0042, ADR-0044, ADR-0047 (Proposed, pull request 24), [ansible/README.md](../ansible/README.md), [roadmap/PHASE_08_AGENTS.md](../roadmap/PHASE_08_AGENTS.md), [governance/ROI_MATRIX.md](../governance/ROI_MATRIX.md), [security/THREAT_MODEL.md](../security/THREAT_MODEL.md) (T-17), [RISK_REGISTER.md](../RISK_REGISTER.md) (R-48)

## Context

On 2026-12-21 the owner asked for a review of the Markdown files on PC Alentejo (`host-ops-01`), and then for the
corrections to be made "all with Ansible", with the source texts in the machine knowledge base and the project
repositories included.

Facts from that review:

- The system drive holds about 23,500 `.md` files. About 470 are the owner's documentation. The rest belong to
  dependencies, tool plugins and installed programs.
- Five agent tools on the host read a global instruction file when a session starts: Claude Code, Devin CLI,
  Codex CLI, GitHub Copilot CLI and Gemini CLI. Each reads a different file in the user profile. Only the Gemini
  file existed where its tool reads it. The Devin file was at the Linux path, which the Windows build does not
  read. The other three tools had none. The owner's working rules (language, branch and pull request, no secrets,
  never weaken a check) therefore reached one tool in five.
- The documents that describe the machine were written on 2026-11-15 and have drifted. They place the containers
  and k3s on WSL, although the Podman machine moved to Hyper-V on 2026-11-30 and WSL has no distribution left.
  They say the Go toolchain is not on PATH, although one has been since 2026-12-11. They name folders that no
  longer exist. One of them exists as three identical copies.
- The machine knowledge base (ADR-0047, Proposed) is the most current layer, but nothing carries its content to
  the files the tools load.
- ADR-0001 rule 4 and ADR-0025 require host configuration to be declarative and applied by the host itself. This
  repository is public, and these documents hold the account name, host paths and working details (ADR-0025
  decision 5).
- Measured on PC Alentejo: Windows folders reach the runner container through a 9p mount. It refuses permission
  changes, and it mounts folders only, not single files. Plain writes in place and new files work. Ansible's own
  `copy` and `replace` fail on it unless `unsafe_writes` is set.

## Decision

We will:

1. **Treat agent instruction files and machine documentation as host configuration** under ADR-0025. An Ansible
   role, `agent_docs`, applies them on the host from the runner container.
2. **Keep the content out of this repository.** The role is generic and public. The content is a private manifest
   on the host, kept with its source texts in the machine knowledge base, which ADR-0047 moves into a private
   repository. The bootstrap script receives the path of the manifest and the folders the role may write under.
   Neither is stored here.
3. **Support two kinds of entry.** A whole file has one source and several destinations: the same rules go to the
   file each tool loads, written exactly as the source. An edit replaces an exact old text with a new text, with
   an expected count, in a document that stays hand-edited, and keeps that document's line endings.
4. **Fail closed, all or nothing.** The module reads and checks every entry before it writes. It refuses the whole
   manifest when an edit finds neither its old nor its new text, or fewer copies of the new text than expected;
   when the changes of one entry undo each other; when a key is written twice; when a path is outside the named
   folders, is not a `.md` file or is in the manifest's own folder; or when a file to change has mixed line
   endings. An edit that is already applied changes nothing. The content is never templated.
5. **Give the run the least access.** The role runs on its own, in two containers. The first has the network and
   no folder of the host, and only clones the branch. The second runs the play with the named folders mounted and
   no network, so nothing that a branch runs can send their content anywhere. Neither has the Podman socket, the
   monitoring network or the secrets folder. With `-Check` the folders are read-only and the run prints the diff.
6. **Back up instead of revert.** The content does not come from this repository, so reverting a commit here does
   not restore a document. Before each change the role copies the original to a restricted folder on the host. The
   README states the rollback (ADR-0025 decision 7).
7. **Check freely, apply on the owner's word.** An agent session may run the role with `-Check`, also from a
   branch (ADR-0025 decision 6). A check runs the code of the branch it names, and decision 5 keeps that code
   without network and without anything to write to. An apply reads `main`: without `-Check` the script refuses
   another branch. The owner starts it, or an agent session does when the owner asks for it in that session. The
   first run on a host follows ADR-0025 decision 8.
8. **Leave the choice of tools to the owner.** The manifest lists which tools get a copy. Writing a tool's
   instruction file does not register that tool (ADR-0042 decision 2).
9. **Change files of other repositories through their own pull requests.** The role changes such a file in its
   working tree only. The change reaches that repository on a branch and through a pull request, under that
   repository's rules. These edits live in a manifest of their own, so that a stale edit in a busy repository
   cannot block the instruction files, and each is removed once merged.
10. **Test the role on every pull request.** CI runs the module's unit tests and a test playbook that covers check
    mode, apply, a second run that changes nothing, and the refusals (ADR-0025 decision 6).

## Options considered

| Option | Benefits | Costs and risks | ROI score |
|---|---|---|---|
| A (chosen): Ansible role, private manifest in the knowledge base | One source for every tool; drift is visible with `-Check`; declarative and repeatable; nothing private in this repository | One Python module to maintain, with its tests; needs the Podman machine up; content is restored from backups, not by a revert | 3.93 (estimate) |
| B: Edit each file by hand (today) | Nothing to build | It is how five tools came to load different rules or none; drift is invisible | Rejected |
| C: One shared file, with each tool's file pointing to it | No copies | Not every tool follows an import. Symbolic links need a privilege the account does not have (assumption: Developer Mode is off). Hard links break silently when a tool rewrites the file | Not scored |
| D: Keep the content in this repository | The simplest role | The repository is public; the texts hold the account name, host paths and working details (ADR-0025 decision 5) | Rejected |
| E: Built-in modules (`copy`, `replace`) instead of a module of our own | No code to own | Measured on the mount on 2026-12-21, in the runner image: `copy` and `replace` fail without `unsafe_writes`; with it, `copy` reports a failure when it creates a file, `replace` turned a CRLF file into LF, and `backup: true` fails. `replace` also works with regular expressions and templated values, and cannot tell an applied edit from a missing anchor | Not scored |

Score for A is an estimate. Values: value 4, frequency 4, cost 5, risk 3, reversibility 4, learning 3. Weighted
sum: 12 + 8 + 15 + 9 + 8 + 3 = 55, divided by 14 = 3.93. Nothing is measured yet: the role has not been applied on
the host.

## Consequences

- Positive:
  - Every tool on the host loads the same rules, from one source.
  - A document that drifts shows up on the next check, as a diff or as a refused edit.
  - The corrections of 2026-12-21 are a reviewable manifest instead of hand edits.
- Negative, and how each is mitigated:
  - **The manifest is a new source of authority.** Whoever can edit it decides what the next apply writes into
    files that every agent loads as instructions (prompt injection, OWASP LLM01). Mitigation: `.md` files only,
    named folders only, the diff of a check run before each apply, the owner starts the apply, and the knowledge
    base moves into a private repository with review (ADR-0047 decision 1).
  - **The runner gets access to the named folders**, which include parts of the user profile: read access in a
    check, write access in an apply. Mitigation: the play container has no network and no Podman socket, which
    is less than the monitoring and aigw runs hold; the image, `ansible-core` and the collection are pinned; an
    apply reads `main`.
  - **Rollback is by backup, not by revert.** Mitigation: decision 6. The backups folder is restricted to the
    account that runs the script, SYSTEM and Administrators.
  - **One stale edit blocks its whole manifest.** Mitigation: decision 9 keeps volatile targets in a manifest of
    their own, and the error names the entry and the file.
  - **A copy edited in place is overwritten** by the next apply. Mitigation: the source text says so in its first
    lines, and the original goes to the backups folder.
- Follow-up tasks (no Jira keys yet):
  - First apply on PC Alentejo, after merge. Not done: the Podman machine stopped answering on 2026-12-21, after
    the measurements above and before the role was written, so the role itself has run in CI only. The manifest
    was checked against the host's files with the module's planning code, outside Ansible.
  - Review T-17 and R-48, drafted with this ADR, in the security review.
  - Add the backups folder to the retention rules of BACKUP_STRATEGY.md.
  - Run the check on a schedule and report drift, with the scheduled runs that ADR-0025 leaves open.
  - Give Legion the same role once it has a runner.

## Security and compliance notes

- **Security review trigger:** yes ([SECURITY_GOVERNANCE.md](../governance/SECURITY_GOVERNANCE.md)): a component
  with write access to folders of the user profile. Drafted for that review: T-17 in
  [THREAT_MODEL.md](../security/THREAT_MODEL.md) and R-48 in [RISK_REGISTER.md](../RISK_REGISTER.md).
- **Trust boundaries.** TB-1 (repository to host) is unchanged in kind: the role's code comes from `main`. There
  is one new flow inside the host, from the knowledge base to the agent instruction files.
- **Data classes.** Public in this repository: the role, its tests and placeholder paths. Internal on the host:
  the manifest, the source texts and the backups. The role handles no secrets: it writes Markdown files only. With
  `--diff`, document text is printed on the console of the person who runs it. CI never sees the manifest.
- **Controls.** The play container has no network. Literal replacement only, with no templating and no regular
  expressions from the manifest. Paths must be absolute Windows paths without `..`. A whole drive cannot be a
  root. Every write is read back and compared.
- **Threats.** T-17: tampering with the manifest or a source text, and code of a checked branch reading private
  documents (see Consequences and decision 5). Tampering with `main` (T-09, ADR-0025) now also reaches the
  documentation folders.
