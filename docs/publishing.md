# Publishing torqpy to PyPI

Brand **torq.py**, PyPI name **torqpy**, import **`torque`**. License **Apache-2.0**.

First publish ships a **pure-Python** sdist + wheel. Native audio (`torque._audio`) is optional: sources and `build_audio.sh` are included in the package; users build locally (see README). Do not upload from a machine that lacks a PyPI API token you control.

## 1. Bump the version

Edit `version` in `pyproject.toml` (and any release notes you keep).

```toml
version = "0.1.0"
```

Commit the bump on a release branch or `main` before building.

## 2. Clean and build

Use a fresh virtualenv so the build toolchain is explicit:

```bash
python3 -m venv .venv-build
source .venv-build/bin/activate
python -m pip install -U pip build twine
rm -rf dist build *.egg-info
python -m build
```

Expected artifacts under `dist/`:

- `torqpy-<version>.tar.gz` — sdist (includes tests + native sources)
- `torqpy-<version>-py3-none-any.whl` — pure-Python wheel (no tests; native sources via package-data)

## 3. Check without uploading

```bash
twine check dist/*
```

Fix any errors before the next step. `twine check` does not need credentials.

## 4. TestPyPI first (recommended)

Create an API token at https://test.pypi.org/manage/account/#api-tokens (scope: entire account or the `torqpy` project once it exists).

```bash
twine upload --repository testpypi dist/*
```

When prompted:

- Username: `__token__`
- Password: the TestPyPI token (including the `pypi-` prefix)

Install from TestPyPI to smoke-test:

```bash
python -m pip install -U --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ torqpy
python -c "import torque; print(torque.__file__)"
```

## 5. Upload to PyPI

Create a **project-scoped** API token at https://pypi.org/manage/account/#api-tokens after the first upload (or an account token for the first release of `torqpy`).

```bash
twine upload dist/*
```

- Username: `__token__`
- Password: the PyPI API token (`pypi-...`)

Prefer environment variables over pasting into the shell history:

```bash
export TWINE_USERNAME=__token__
export TWINE_PASSWORD=pypi-...   # TestPyPI or PyPI token
twine upload --repository testpypi dist/*   # or: twine upload dist/*
```

## 6. After upload

- Confirm the project page: https://pypi.org/project/torqpy/
- From a clean env: `pip install torqpy` then `import torque`
- For audio: build the native extension as documented in the README

## Notes

- Do **not** commit `dist/`, `build/`, or `*.egg-info/`.
- Do **not** ship prebuilt `.so` files in the first release; keep the wheel `py3-none-any`.
- A future release may add a setuptools `Extension` for `_audio` / `_vm` if you want pip to compile on install.
- Vendored STK under `torque/native/stk/` keeps its own MIT-style license file; the Python package remains Apache-2.0.
