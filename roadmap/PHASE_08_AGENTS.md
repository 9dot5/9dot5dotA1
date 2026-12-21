# Phase 08 — Agents

**Owner:** Rui Silva (`9dot5`) · **Review by:** 2027-01-25

**Status:** Proposed · **Duration:** to be sized · **Related:** AGENT_STRATEGY.md, MCP_STRATEGY.md, ADR-0010

## Objective

Deploy governed agents for checking, scanning and documenting, using the MCP servers
defined in MCP_STRATEGY.md.

## Deliverables

- [ ] Governance agent: checks ADR metadata, links and status lifecycle
- [ ] Security agent: runs scans and opens findings; cannot suppress findings
- [ ] Documentation agent: proposes fixes for broken links and stale metadata
- [ ] MCP servers (Knowledge, Governance, Security, Architecture) with scoped tokens
- [ ] Monthly evaluation process from AGENT_STRATEGY.md running
- [ ] Orchestrator identity and a second agent host on PC Alentejo (ADR-0034, Accepted)
- [ ] Identities per tool (Claude Code, Devin and others), leases on shared resources, and the external workstation class ([ADR-0042](../adr/ADR-0042-multi-agent-coexistence.md), Proposed)
- [ ] Audit sink on PC Alentejo (Elasticsearch, ADR-0035, Accepted), so that agent sessions can start
- [ ] Work queue for the agent dev loop, bounded automatic merge into integration branches, one repository per client ([ADR-0043](../adr/ADR-0043-agent-work-queue.md), Proposed)
- [ ] PC Alentejo commits on the same terms as Legion, with tool and host trailers, until per-host agent identities are active ([ADR-0044](../adr/ADR-0044-pc-alentejo-commit-host.md), Accepted 2026-11-08)
- [ ] Agent instruction files and machine documentation applied by an Ansible role from a private manifest, so that every tool on a host loads the same rules ([ADR-0048](../adr/ADR-0048-agent-instruction-files.md), Proposed)

## Exit criteria

- Each agent passes its evaluation on a fixed test set.
- Each agent's permissions are documented and match the role in ACCESS_CONTROL.md.

## Dependencies

Phase 02 (security controls), Phase 05 (retrieval), Phase 06 (automation engine).
