"""Test helper: a small Amazon States Language interpreter for the subset asl.py uses.

It runs the same definition CDK deploys, with Lambda tasks replaced by Python callables, so the
tests prove the deployed loop's round cap. Supported: Pass, Task (lambda:invoke), Choice (And,
NumericLessThanEquals[Path]), Map (INLINE, sequential), Succeed, Fail, Parameters / ItemSelector
with .$ paths and the intrinsics States.MathAdd and States.ArrayRange, ResultSelector, ResultPath,
Retry (no sleeping) and Catch.
"""
import copy
import re


class ExecutionFailed(Exception):
    def __init__(self, error, cause):
        super().__init__(f"{error}: {cause}")
        self.error, self.cause = error, cause


def _get(path, data, ctx):
    if path == "$":
        return data
    root, rest = (ctx, path[2:]) if path.startswith("$$") else (data, path[1:])
    cur = root
    for part in [p for p in rest.split(".") if p]:
        cur = cur[part]
    return cur


def _intrinsic(expr, data, ctx):
    m = re.fullmatch(r"States\.(\w+)\((.*)\)", expr)
    name, args = m.group(1), [a.strip() for a in m.group(2).split(",")]
    vals = [_get(a, data, ctx) if a.startswith("$") else int(a) for a in args]
    if name == "MathAdd":
        return vals[0] + vals[1]
    if name == "ArrayRange":
        start, end, step = vals
        return list(range(start, end + 1, step))
    raise NotImplementedError(name)


def _render(template, data, ctx):
    if isinstance(template, dict):
        out = {}
        for k, v in template.items():
            if k.endswith(".$"):
                out[k[:-2]] = _intrinsic(v, data, ctx) if v.startswith("States.") else copy.deepcopy(_get(v, data, ctx))
            else:
                out[k] = _render(v, data, ctx)
        return out
    if isinstance(template, list):
        return [_render(v, data, ctx) for v in template]
    return template


def _set(data, path, value):
    if path is None:
        return data
    if path == "$":
        return value
    out = copy.deepcopy(data)
    cur = out
    parts = path[2:].split(".")
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value
    return out


def _choice_ok(rule, data):
    if "And" in rule:
        return all(_choice_ok(r, data) for r in rule["And"])
    v = _get(rule["Variable"], data, {})
    if "NumericLessThanEqualsPath" in rule:
        return v <= _get(rule["NumericLessThanEqualsPath"], data, {})
    if "NumericLessThanEquals" in rule:
        return v <= rule["NumericLessThanEquals"]
    raise NotImplementedError(rule)


def _matches(names, error):
    return "States.ALL" in names or error in names


class Execution:
    def __init__(self, definition, functions: dict, max_transitions=500):
        self.definition = definition
        self.functions = functions  # "ProFn" -> callable(payload) -> result
        self.max_transitions = max_transitions
        self.history: list[str] = []
        self.task_calls: list[tuple[str, dict]] = []

    def run(self, data):
        return self._run_machine(self.definition, data, {})

    def _run_machine(self, machine, data, ctx):
        name = machine["StartAt"]
        while True:
            if len(self.history) >= self.max_transitions:
                raise ExecutionFailed("States.Timeout", "too many transitions")
            self.history.append(name)
            st = machine["States"][name]
            t = st["Type"]
            if t == "Pass":
                data = _set(data, st.get("ResultPath", "$"), _render(st["Parameters"], data, ctx)) \
                    if "Parameters" in st else data
            elif t == "Choice":
                nxt = next((r["Next"] for r in st["Choices"] if _choice_ok(r, data)), st.get("Default"))
                name = nxt
                continue
            elif t == "Task":
                try:
                    result = self._task(st, data, ctx)
                    data = _set(data, st.get("ResultPath", "$"), result)
                except ExecutionFailed as e:
                    c = next((c for c in st.get("Catch", []) if _matches(c["ErrorEquals"], e.error)), None)
                    if not c:
                        raise
                    data = _set(data, c.get("ResultPath", "$"), {"Error": e.error, "Cause": e.cause})
                    name = c["Next"]
                    continue
            elif t == "Map":
                try:
                    items = _get(st["ItemsPath"], data, ctx)
                    results = []
                    for i, item in enumerate(items):
                        ictx = {"Map": {"Item": {"Index": i, "Value": item}}}
                        idata = _render(st["ItemSelector"], data, ictx)
                        results.append(self._run_machine(st["ItemProcessor"], idata, ictx))
                    data = _set(data, st.get("ResultPath", "$"), results)
                except ExecutionFailed as e:
                    c = next((c for c in st.get("Catch", []) if _matches(c["ErrorEquals"], e.error)), None)
                    if not c:
                        raise
                    data = _set(data, c.get("ResultPath", "$"), {"Error": e.error, "Cause": e.cause})
                    name = c["Next"]
                    continue
            elif t == "Succeed":
                return data
            elif t == "Fail":
                raise ExecutionFailed(st.get("Error", "States.Failed"), st.get("Cause", ""))
            else:
                raise NotImplementedError(t)
            if st.get("End"):
                return data
            name = st["Next"]

    def _task(self, st, data, ctx):
        params = _render(st["Parameters"], data, ctx)
        fn_var = params["FunctionName"].strip("${}")
        payload = params["Payload"]
        attempts = {}
        while True:
            self.task_calls.append((fn_var, payload))
            try:
                out = {"Payload": self.functions[fn_var](copy.deepcopy(payload))}
                break
            except Exception as e:  # Lambda reports the exception class name as the error
                err = type(e).__name__
                rule = next((r for r in st.get("Retry", []) if _matches(r["ErrorEquals"], err)), None)
                n = attempts.get(id(rule), 0)
                if rule and n < rule.get("MaxAttempts", 3):
                    attempts[id(rule)] = n + 1  # (no sleeping locally)
                    continue
                raise ExecutionFailed(err, str(e)) from e
        if "ResultSelector" in st:
            out = _render(st["ResultSelector"], out, ctx)
        return out
