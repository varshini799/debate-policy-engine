import os
import sys
from pathlib import Path

import aws_cdk as cdk

sys.path.insert(0, str(Path(__file__).resolve().parent))
from infra.stack import DebateStack  # noqa: E402
from scripts.build_lambda import build  # noqa: E402

code_dir = str(build())  # bundle Lambda code + jsonschema before synth, so `cdk deploy` is one command
app = cdk.App()
DebateStack(app, "DebatePolicyEngineStack", code_dir=code_dir,
            env=cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region="us-east-1"))
app.synth()
