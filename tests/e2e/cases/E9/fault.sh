#!/bin/sh
# Seeded fault for case E9: A hook declared by a module but not registered.
# Stub created by Epic 28. Epic 2 replaces this file with the real fault.
# Contract: apply the fault inside "$E2E_STATE"; run.sh then runs with the same E2E_STATE.
echo "E9 fault: not-built"
exit 77
