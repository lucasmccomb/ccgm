---
paths:
  - "**/*.test.*"
  - "**/*.spec.*"
  - "**/tests/**"
  - "**/test/**"
  - "**/__tests__/**"
  - "**/e2e/**"
---
# Generative Testing: Property and Differential Tests

Write example tests for the cases the author thought of. Add a property or differential test when the code has a rule that must hold for all inputs, or an old system that defines correct. The generator finds inputs the author did not think of, so the test is not biased the way the code is.

## When to Add a Property Test

| Code | Property |
|------|----------|
| Parser, serializer, encoder | Round-trip |
| Normalizer, formatter, sorter, dedupe | Idempotency, invariant |
| Money, quantities, balances | Invariant (totals conserved, never negative) |
| Retry, migration, replay | Idempotency |
| Optimized version of a naive one | Equivalence |

## Four Shapes

- **Round-trip:** `decode(encode(x)) == x`.
- **Invariant:** a fact holds for every output, such as `sum(split(total, n)) == total`.
- **Idempotency:** `f(f(x)) == f(x)`.
- **Equivalence:** `fast(x) == naive(x)`.

```ts
// fast-check: round-trip
fc.assert(fc.property(fc.jsonValue(), (v) => deepEqual(decode(encode(v)), v)))
```

```python
# Hypothesis: invariant
@given(st.integers(min_value=0), st.integers(min_value=1, max_value=50))
def test_split_conserves_total(total, n):
    assert sum(split(total, n)) == total
```

```rust
// proptest: idempotency
proptest! { #[test] fn normalize_is_idempotent(s in ".*") { prop_assert_eq!(normalize(&normalize(&s)), normalize(&s)); } }
```

Libraries: fast-check (TypeScript), Hypothesis (Python), proptest (Rust). Use the project's existing one; add a dev dependency only when none exists.

Rules:
- Let the library generate inputs. A hand-written list of "random" values repeats the author's bias.
- Keep the shrunk failing input as a plain example test.
- Print the seed on failure so it reproduces; do not pin one seed for every run.

## Differential Tests

For a migration or rewrite, run the old system as the oracle and compare it to the new one.

1. Feed both the same inputs: generated, or sampled from production logs or fixtures.
2. Normalize differences that do not matter (key order, timestamps, generated ids, whitespace).
3. Keep an approved-differences list in the repo. Each entry names the input class and why the new behavior is correct.
4. Fail on any difference not on the list.
