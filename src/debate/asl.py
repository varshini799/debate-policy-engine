"""The Step Functions definition (Amazon States Language), as plain data.

CDK deploys exactly this dict (with ${...} substituted by Lambda ARNs), and the tests execute the
same dict with tests/sfn_local.py, so the round cap that is tested is the round cap that is deployed.
"""
from . import config

RETRYABLE = ["TransientError", "Lambda.ServiceException", "Lambda.AWSLambdaException",
             "Lambda.SdkClientException", "Lambda.TooManyRequestsException"]
# Bedrock throttling (quota: 10 requests/min) gets a patient retry; Lambda service hiccups a quick one.
RETRY = [{"ErrorEquals": ["TransientError"], "IntervalSeconds": 10, "MaxAttempts": 10, "BackoffRate": 2.0,
          "MaxDelaySeconds": 90, "JitterStrategy": "FULL"},
         {"ErrorEquals": RETRYABLE[1:], "IntervalSeconds": 2, "MaxAttempts": 3, "BackoffRate": 2.0,
          "JitterStrategy": "FULL"}]
CATCH = [{"ErrorEquals": ["States.ALL"], "ResultPath": "$.error", "Next": "MarkFailed"}]


def _invoke(fn_var: str, payload: dict, nxt: str | None, result_path="$.last", catch=CATCH, selector=None):
    st = {"Type": "Task", "Resource": "arn:aws:states:::lambda:invoke",
          "Parameters": {"FunctionName": "${" + fn_var + "}", "Payload": payload},
          "ResultSelector": selector or {"result.$": "$.Payload"},
          "ResultPath": result_path, "Retry": RETRY}
    if catch:
        st["Catch"] = catch
    st.update({"Next": nxt} if nxt else {"End": True})
    return st


def definition() -> dict:
    keep = {"debate_id.$": "$.debate_id", "cap.$": "$.cap"}
    return {
        "Comment": "Debate-to-decision: N rounds (PRO then CON) -> score -> bias check -> verdict -> record -> email",
        "TimeoutSeconds": 3600,  # backstop only; rounds are capped by RoundCheck
        "StartAt": "InitDebate",
        "States": {
            "InitDebate": {"Type": "Pass", "Parameters": keep | {"round": 1}, "Next": "ProTurn"},
            "ProTurn": _invoke("ProFn", {"debate_id.$": "$.debate_id", "round.$": "$.round", "side": "PRO"},
                               "ConTurn", result_path=None),
            "ConTurn": _invoke("ConFn", {"debate_id.$": "$.debate_id", "round.$": "$.round", "side": "CON"},
                               "NextRound", result_path=None),
            "NextRound": {"Type": "Pass", "Parameters": keep | {"round.$": "States.MathAdd($.round, 1)"},
                          "Next": "RoundCheck"},
            # The ONLY way back into the loop. Two guards: the requested cap and the hard maximum.
            "RoundCheck": {"Type": "Choice", "Choices": [{
                "And": [{"Variable": "$.round", "NumericLessThanEqualsPath": "$.cap"},
                        {"Variable": "$.round", "NumericLessThanEquals": config.HARD_MAX_ROUNDS}],
                "Next": "ProTurn"}], "Default": "ListRounds"},
            "ListRounds": {"Type": "Pass", "Parameters": keep | {"rounds.$": "States.ArrayRange(1, $.cap, 1)"},
                           "Next": "ScoreRounds"},
            "ScoreRounds": {
                "Type": "Map", "ItemsPath": "$.rounds", "MaxConcurrency": 1,
                "ItemSelector": {"debate_id.$": "$.debate_id", "round.$": "$$.Map.Item.Value", "mode": "score"},
                "ItemProcessor": {"ProcessorConfig": {"Mode": "INLINE"}, "StartAt": "ScoreRound", "States": {
                    "ScoreRound": _invoke("JudgeFn", {"debate_id.$": "$.debate_id", "round.$": "$.round",
                                                      "mode": "score"}, None, result_path=None, catch=None)}},
                "ResultPath": None, "Catch": CATCH, "Next": "BiasCheck"},
            "BiasCheck": _invoke("JudgeFn", {"debate_id.$": "$.debate_id", "mode": "bias"}, "Verdict", result_path=None),
            "Verdict": _invoke("JudgeFn", {"debate_id.$": "$.debate_id", "mode": "verdict"}, "EmitRecord", result_path=None),
            "EmitRecord": _invoke("EmitFn", {"debate_id.$": "$.debate_id"}, "Notify", result_path="$.record",
                                  selector={"status.$": "$.Payload.status"}),
            # Email failure must not fail a finished debate.
            "Notify": _invoke("NotifyFn", {"debate_id.$": "$.debate_id"}, "Done", result_path=None,
                              catch=[{"ErrorEquals": ["States.ALL"], "ResultPath": "$.notify_error", "Next": "Done"}]),
            "Done": {"Type": "Succeed"},
            "MarkFailed": {"Type": "Task", "Resource": "arn:aws:states:::lambda:invoke",
                           "Parameters": {"FunctionName": "${MarkFailedFn}",
                                          "Payload": {"debate_id.$": "$.debate_id", "error.$": "$.error"}},
                           "ResultPath": None,
                           "Retry": RETRY, "Next": "Failed"},
            "Failed": {"Type": "Fail", "Error": "DebateFailed", "Cause": "See the debate's audit log"},
        },
    }


FUNCTION_VARS = ["ProFn", "ConFn", "JudgeFn", "EmitFn", "NotifyFn", "MarkFailedFn"]
