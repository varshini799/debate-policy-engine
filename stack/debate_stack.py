"""One stack: DynamoDB, 7 Lambdas, Step Functions, HTTP API, SES permissions, IAM, CloudWatch.

build_lambda_bundle()  copies lambda/ + jsonschema (Linux wheels, no Docker) into build/lambda
DebateStack            every AWS resource
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_apigatewayv2_integrations as integ
from aws_cdk import aws_cloudwatch as cw
from aws_cdk import aws_dynamodb as ddb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as _lambda
from aws_cdk import aws_logs as logs
from aws_cdk import aws_stepfunctions as sfn
from constructs import Construct

ROOT = Path(__file__).resolve().parent.parent
LAMBDA_DIR = ROOT / "lambda"
sys.path.insert(0, str(LAMBDA_DIR))   # the stack reuses the Lambda's own workflow + config
import config  # noqa: E402
import workflow  # noqa: E402

# typing-extensions is listed explicitly: pip evaluates the "python_version < 3.13" marker against the
# LOCAL interpreter, not Lambda's 3.12, so it would otherwise be left out and the Lambda fails on import.
LAMBDA_DEPS = ["jsonschema==4.23.0", "typing-extensions>=4.12"]


def build_lambda_bundle() -> str:
    """lambda/* + dependencies -> build/lambda (what every function runs). Returns the folder."""
    deps, out = ROOT / "build" / "deps", ROOT / "build" / "lambda"
    stamp = deps / ".done"
    if not stamp.exists() or stamp.read_text() != " ".join(LAMBDA_DEPS):
        shutil.rmtree(deps, ignore_errors=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--target", str(deps),
                        "--platform", "manylinux2014_x86_64", "--implementation", "cp", "--python-version", "3.12",
                        "--only-binary=:all:", "--upgrade", *LAMBDA_DEPS], check=True)
        stamp.write_text(" ".join(LAMBDA_DEPS))
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(deps, out, ignore=shutil.ignore_patterns(".done", "*.dist-info", "__pycache__"))
    shutil.copytree(LAMBDA_DIR, out, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    return str(out)

MODEL_ID = config.MODEL_ID
FM_REGIONS = ["us-east-1", "us-east-2", "us-west-2"]  # where the us. inference profile routes
FM_ID = "anthropic.claude-sonnet-4-6"


class DebateStack(Stack):
    def __init__(self, scope: Construct, cid: str, *, code_dir: str, **kw):
        super().__init__(scope, cid, **kw)
        sender = self.node.try_get_context("sender_email") or ""
        faults = str(self.node.try_get_context("faults") or "true").lower()

        table = ddb.Table(self, "Debates",
                          partition_key=ddb.Attribute(name="pk", type=ddb.AttributeType.STRING),
                          sort_key=ddb.Attribute(name="sk", type=ddb.AttributeType.STRING),
                          billing_mode=ddb.BillingMode.PAY_PER_REQUEST, time_to_live_attribute="ttl",
                          removal_policy=RemovalPolicy.DESTROY)

        code = _lambda.Code.from_asset(code_dir)
        env = {"TABLE_NAME": table.table_name, "MODEL_ID": MODEL_ID, "FAULTS_ENABLED": faults,
               "TTL_DAYS": "30"}

        def fn(name, handler, timeout, extra_env=None, memory=512):
            lg = logs.LogGroup(self, f"{name}Logs", retention=logs.RetentionDays.TWO_WEEKS,
                               removal_policy=RemovalPolicy.DESTROY)
            f = _lambda.Function(self, name, runtime=_lambda.Runtime.PYTHON_3_12, code=code,
                                 handler=f"handler.{handler}", timeout=Duration.seconds(timeout),
                                 memory_size=memory, environment=env | (extra_env or {}), log_group=lg)
            table.grant_read_write_data(f)
            return f

        api_fn = fn("ApiFn", "api_handler", 15)
        # Long timeouts: Bedrock calls may wait out throttling (10 requests/min quota) inside botocore retries.
        pro_fn = fn("ProFn", "pro_handler", 300)
        con_fn = fn("ConFn", "con_handler", 300)
        judge_fn = fn("JudgeFn", "judge_handler", 600)
        emit_fn = fn("EmitFn", "emit_handler", 30)
        notify_fn = fn("NotifyFn", "notify_handler", 30, {"SENDER_EMAIL": sender})
        failed_fn = fn("MarkFailedFn", "mark_failed_handler", 15)

        # Bedrock through IAM only: the inference profile and the models it routes to. No API key.
        bedrock = iam.PolicyStatement(
            actions=["bedrock:InvokeModel"],
            resources=[f"arn:aws:bedrock:{self.region}:{self.account}:inference-profile/{MODEL_ID}"]
                      + [f"arn:aws:bedrock:{r}::foundation-model/{FM_ID}" for r in FM_REGIONS])
        for f in (pro_fn, con_fn, judge_fn):
            f.add_to_role_policy(bedrock)
        notify_fn.add_to_role_policy(iam.PolicyStatement(
            actions=["ses:SendRawEmail", "ses:SendEmail"],
            resources=[f"arn:aws:ses:{self.region}:{self.account}:identity/*"]))

        fns = {"ProFn": pro_fn, "ConFn": con_fn, "JudgeFn": judge_fn, "EmitFn": emit_fn,
               "NotifyFn": notify_fn, "MarkFailedFn": failed_fn}
        sm_logs = logs.LogGroup(self, "StateMachineLogs", retention=logs.RetentionDays.TWO_WEEKS,
                                removal_policy=RemovalPolicy.DESTROY)
        sm = sfn.StateMachine(
            self, "DebateStateMachine",
            definition_body=sfn.DefinitionBody.from_string(json.dumps(workflow.definition())),
            definition_substitutions={k: f.function_arn for k, f in fns.items()},
            logs=sfn.LogOptions(destination=sm_logs, level=sfn.LogLevel.ALL, include_execution_data=False),
            tracing_enabled=True)
        for f in fns.values():
            f.grant_invoke(sm)
        sm.grant_start_execution(api_fn)
        api_fn.add_environment("STATE_MACHINE_ARN", sm.state_machine_arn)

        api = apigw.HttpApi(self, "Api", description="Debate engine (unauthenticated demo)")
        li = integ.HttpLambdaIntegration("ApiInteg", api_fn)
        for path, method in [("/", "GET"), ("/debates", "POST"), ("/debates/{id}", "GET"),
                             ("/debates/{id}/audit", "GET"), ("/debates/{id}/validate", "GET")]:
            api.add_routes(path=path, methods=[apigw.HttpMethod(method)], integration=li)
        # Unauthenticated demo: throttle so nobody can run up a Bedrock bill.
        api.default_stage.node.default_child.add_property_override(
            "DefaultRouteSettings", {"ThrottlingBurstLimit": 20, "ThrottlingRateLimit": 10})

        # ---- CloudWatch: metrics come from EMF log lines printed by emit / mark_failed
        def m(name, stat="Sum"):
            return cw.Metric(namespace="DebateEngine", metric_name=name, statistic=stat, period=Duration.minutes(5))
        failed_alarm = cw.Alarm(self, "DebatesFailedAlarm", metric=m("DebatesFailed"), threshold=1,
                                evaluation_periods=1, treat_missing_data=cw.TreatMissingData.NOT_BREACHING,
                                comparison_operator=cw.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
                                alarm_description="A debate ended in FAILED")
        cap_alarm = cw.Alarm(self, "RoundCapExceededAlarm", metric=m("RoundCapExceeded"), threshold=1,
                             evaluation_periods=1, treat_missing_data=cw.TreatMissingData.NOT_BREACHING,
                             comparison_operator=cw.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
                             alarm_description="Invariant breach: a record had more rounds than its cap (should never fire)")
        dash = cw.Dashboard(self, "Dashboard", dashboard_name=f"{cid}-debates")
        dash.add_widgets(
            cw.GraphWidget(title="Debates", left=[m("DebatesCompleted"), m("DebatesFailed")], width=8),
            cw.GraphWidget(title="Rounds executed (max) vs cap breaches", left=[m("RoundsExecuted", "Maximum")],
                           right=[m("RoundCapExceeded")], width=8),
            cw.GraphWidget(title="Degradation", left=[m("LookupFailures"), m("OutputRepairs"), m("Fallbacks"),
                                                      m("BiasFlagged")], width=8))
        dash.add_widgets(
            cw.AlarmStatusWidget(title="Alarms", alarms=[failed_alarm, cap_alarm], width=8),
            cw.GraphWidget(title="Step Functions executions", width=16, left=[
                sm.metric_succeeded(period=Duration.minutes(5)), sm.metric_failed(period=Duration.minutes(5)),
                sm.metric_timed_out(period=Duration.minutes(5))]))

        CfnOutput(self, "Url", value=api.api_endpoint + "/")
        CfnOutput(self, "StateMachineArn", value=sm.state_machine_arn)
        CfnOutput(self, "TableName", value=table.table_name)
        CfnOutput(self, "DashboardUrl", value=f"https://{self.region}.console.aws.amazon.com/cloudwatch/home"
                                           f"?region={self.region}#dashboards:name={cid}-debates")
