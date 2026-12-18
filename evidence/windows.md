# Native Windows verification

- Python: 3.14.7 on Windows.
- `python -m unittest discover -s tests -q`: 20 tests passed.
- `python -m scripts.crash_demo`: staged update lost on writer death; published update survived and was reopened from disk.
- Loopback demo loaded 10,000 synthetic products. An exact model query (`mk000019`) returned `sku-000019` and visited one posting.

These are process-crash checks, not power-loss tests.
