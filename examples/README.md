# Example fixtures

`sample-monorepo/` is an intentionally tiny synthetic workspace. Its `pnpm-workspace.yaml`, package manifests, TypeScript files, and folders exercise basic multi-service detection. It is not a working app and does not install dependencies.

Preview it without modifying any files:

```bash
python3 repomoor.py examples/sample-monorepo --json
python3 repomoor.py examples/sample-monorepo --doctor
```

If you want to test `--apply`, copy the sample into a disposable temporary directory first so this example fixture remains clean:

```bash
mkdir -p /tmp/repomoor-demo
cp -R examples/sample-monorepo/. /tmp/repomoor-demo/
python3 repomoor.py /tmp/repomoor-demo --apply --integrate --json
```

`/tmp` is a POSIX example; use a different disposable directory on Windows.

## A change that breaks what agents are told

`context_regression.py` builds a small monorepo in a temporary folder, applies a change that passes the project's tests, shows what
RepoMoor reports, and repairs it. It needs only Python.

```bash
python3 examples/context_regression.py
```
