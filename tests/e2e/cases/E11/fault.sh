#!/bin/sh
# Seeded fault for case E11: The merge step calling gh directly, past ccgm-swarm merge.
# Stub created by Epic 28. Epic 16 replaces this file with the real fault.
# Contract: apply the fault inside "$E2E_STATE"; run.sh then runs with the same E2E_STATE.
echo "E11 fault: not-built"
exit 77
