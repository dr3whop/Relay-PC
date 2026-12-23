---
name: Feature plan
about: Explain the outcome, code, build steps and proof
title: "[Plan] "
labels: ""
assignees: ""
---

## Outcome

What request should work? State the expected result and scope.

## Current code and proposed changes

Name existing files and functions. What is reusable? For each new component give its proposed file, caller, inputs, outputs, data changes and failure behavior.

## Resources and dependencies

Link the build guide and official references. Note prerequisite issues, versions, hardware, licensing, offline assets and any experiment needed to confirm compatibility.

## Implementation sequence

1. Reproduce the current limitation with synthetic data.
2. Describe the smallest working change and how it connects to existing code.
3. Cover permissions, cancellation, recovery and interface changes where relevant.

## Proof and rollback

Give the test command or steps, expected result, failure case and rollback. Identify what is simulated and what needs a live PC. Exclude private data.
