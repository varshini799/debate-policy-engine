"""Build the Lambda code bundle in build/lambda (no Docker needed). Called by app.py on every synth.

  src/debate/**                      -> build/lambda/debate/
  schemas/decision-record.schema.json-> build/lambda/debate/schemas/
  data/evidence_corpus.json          -> build/lambda/debate/data/
  web/index.html                     -> build/lambda/debate/web/
  jsonschema (+ deps, manylinux wheels for Python 3.12 x86_64) -> build/lambda/

app.py calls this automatically, so `cdk deploy` alone is enough.
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "lambda"
DEPS = ROOT / "build" / "deps"
# typing-extensions is listed explicitly: pip evaluates the "python_version < 3.13" marker against the
# LOCAL interpreter, not the 3.12 target, so it would otherwise be left out and Lambda import fails.
REQS = ["jsonschema==4.23.0", "typing-extensions>=4.12"]


def build():
    if not (DEPS / ".done").exists() or (DEPS / ".done").read_text() != " ".join(REQS):
        shutil.rmtree(DEPS, ignore_errors=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--target", str(DEPS),
                        "--platform", "manylinux2014_x86_64", "--implementation", "cp", "--python-version", "3.12",
                        "--only-binary=:all:", "--upgrade", *REQS], check=True)
        (DEPS / ".done").write_text(" ".join(REQS))
    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(DEPS, OUT, ignore=shutil.ignore_patterns(".done", "*.dist-info", "__pycache__"))
    pkg = OUT / "debate"
    shutil.copytree(ROOT / "src" / "debate", pkg, ignore=shutil.ignore_patterns("__pycache__"))
    for src, sub in [("schemas/decision-record.schema.json", "schemas"), ("data/evidence_corpus.json", "data"),
                     ("web/index.html", "web")]:
        (pkg / sub).mkdir(exist_ok=True)
        shutil.copy2(ROOT / src, pkg / sub)
    return OUT


if __name__ == "__main__":
    print(build())
