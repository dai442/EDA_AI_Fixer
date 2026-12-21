# Agent contracts

Canonical JSON contracts for the AI Agent, evidence, capability boundaries,
multi-model proposals, and normalized plans.

Safety invariants:

- model proposals and agent plans set `executionAllowed` to `false`;
- non-`available` capabilities cannot allow automatic approval;
- executable actions require targets, evidence, and verification expectations;
- `confirm`, `suggest`, and `refuse` actions require explicit human approval;
- an action proposal must have valid confidence and risk ranges.

Generated schemas are consumed by Python validation and future MCP/model adapters.
