import os

import aws_cdk as cdk

from stack.debate_stack import DebateStack, build_lambda_bundle

app = cdk.App()
DebateStack(app, "DebatePolicyEngineStack", code_dir=build_lambda_bundle(),
            env=cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region="us-east-1"))
app.synth()
