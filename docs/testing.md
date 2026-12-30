# How kubefix is tested

```console
uv run python scripts/lint.py
uv run pytest tests/unit
uv run pytest tests/integration -n 6
```

The integration suite creates one cluster, `kubefix-test`, and plays all 10 scenarios in parallel. For
each one it proves that:

1. the broken state fails exactly the expected checks;
2. the shortcut fails exactly the one safety check it should, while the app works;
3. the correct fix passes, and so do other valid fixes for four of the scenarios.

It also proves that containers, clusters and the kubeconfig of the user did not change. Set
`KUBEFIX_PROOF_OUT` to a file name to keep the evidence as JSON.
