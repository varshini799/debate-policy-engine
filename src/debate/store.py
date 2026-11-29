"""Persistence. One DynamoDB table, one partition per debate.

PK DEBATE#{id}
  SK META                status, cap, input, email_status, counters
  SK TURN#R{n}-{SIDE}    turn object
  SK SCORE#R{n}-{SIDE}   score object
  SK RESCORE#R{n}-{SIDE} equal-length rescore (bias guard)
  SK BIAS                bias_check object
  SK VERDICT             verdict object
  SK AUDIT#{seq:06d}     audit event
  SK RECORD              the validated decision record

Objects are stored as a JSON string in `data` so floats and nesting round-trip exactly.
MemoryStore has the same interface for tests and local runs.
"""
import json
import os
import threading
import time
from datetime import datetime, timezone


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class BaseStore:
    # --- primitives implemented by subclasses ---
    def put(self, debate_id, sk, obj): ...
    def get(self, debate_id, sk): ...
    def query(self, debate_id, prefix): ...
    def update_meta(self, debate_id, **fields): ...
    def next_seq(self, debate_id) -> int: ...
    def put_if_absent(self, debate_id, sk, obj) -> bool: ...

    # --- helpers ---
    def meta(self, debate_id):
        return self.get(debate_id, "META")

    def audit(self, debate_id, step, actor, event, detail=None):
        seq = self.next_seq(debate_id)
        ev = {"seq": seq, "ts": now_iso(), "step": step, "actor": actor, "event": event,
              "detail": detail or {}}
        self.put(debate_id, f"AUDIT#{seq:06d}", ev)
        if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):  # also to CloudWatch Logs
            print(json.dumps({"audit": ev, "debate_id": debate_id}))
        return ev

    def audit_log(self, debate_id):
        return self.query(debate_id, "AUDIT#")

    def turns(self, debate_id):
        return sorted(self.query(debate_id, "TURN#"), key=lambda t: (int(t["turn_id"][1]), t["side"] != "PRO"))


class MemoryStore(BaseStore):
    def __init__(self):
        self.items: dict[tuple, dict] = {}
        self.lock = threading.Lock()

    def put(self, debate_id, sk, obj):
        with self.lock:
            self.items[(debate_id, sk)] = json.loads(json.dumps(obj))

    def put_if_absent(self, debate_id, sk, obj):
        with self.lock:
            if (debate_id, sk) in self.items:
                return False
            self.items[(debate_id, sk)] = json.loads(json.dumps(obj))
            return True

    def get(self, debate_id, sk):
        with self.lock:
            v = self.items.get((debate_id, sk))
            return json.loads(json.dumps(v)) if v is not None else None

    def query(self, debate_id, prefix):
        with self.lock:
            keys = sorted(k for k in self.items if k[0] == debate_id and k[1].startswith(prefix))
            return [json.loads(json.dumps(self.items[k])) for k in keys]

    def update_meta(self, debate_id, **fields):
        with self.lock:
            m = self.items.setdefault((debate_id, "META"), {})
            m.update(json.loads(json.dumps(fields)))

    def next_seq(self, debate_id):
        with self.lock:
            m = self.items.setdefault((debate_id, "META"), {})
            m["audit_seq"] = m.get("audit_seq", 0) + 1
            return m["audit_seq"]


class DynamoStore(BaseStore):
    def __init__(self, table_name=None):
        import boto3
        self.table = boto3.resource("dynamodb").Table(table_name or os.environ["TABLE_NAME"])
        self.ttl_days = int(os.environ.get("TTL_DAYS", "30"))

    def _pk(self, debate_id):
        return f"DEBATE#{debate_id}"

    def _ttl(self):
        return int(time.time()) + self.ttl_days * 86400

    def put(self, debate_id, sk, obj):
        self.table.put_item(Item={"pk": self._pk(debate_id), "sk": sk,
                                  "data": json.dumps(obj, ensure_ascii=False), "ttl": self._ttl()})

    def put_if_absent(self, debate_id, sk, obj):
        from botocore.exceptions import ClientError
        try:
            self.table.put_item(
                Item={"pk": self._pk(debate_id), "sk": sk,
                      "data": json.dumps(obj, ensure_ascii=False), "ttl": self._ttl()},
                ConditionExpression="attribute_not_exists(pk)")
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def get(self, debate_id, sk):
        r = self.table.get_item(Key={"pk": self._pk(debate_id), "sk": sk}, ConsistentRead=True)
        item = r.get("Item")
        if not item:
            return None
        if sk == "META":
            return json.loads(item.get("data", "{}")) | {k: _plain(v) for k, v in item.items()
                                                         if k not in ("pk", "sk", "data", "ttl")}
        return json.loads(item["data"])

    def query(self, debate_id, prefix):
        from boto3.dynamodb.conditions import Key
        out, kw = [], {"KeyConditionExpression": Key("pk").eq(self._pk(debate_id)) & Key("sk").begins_with(prefix),
                       "ConsistentRead": True}
        while True:
            r = self.table.query(**kw)
            out += [json.loads(i["data"]) for i in r["Items"]]
            if "LastEvaluatedKey" not in r:
                return out
            kw["ExclusiveStartKey"] = r["LastEvaluatedKey"]

    def update_meta(self, debate_id, **fields):
        # META keeps scalar fields as top-level attributes (atomic counters need that);
        # nested values are stored as JSON strings and decoded by get().
        names, values, sets = {}, {}, []
        for i, (k, v) in enumerate(fields.items()):
            names[f"#f{i}"] = k
            values[f":v{i}"] = json.dumps(v) if isinstance(v, (dict, list)) else v
            sets.append(f"#f{i} = :v{i}")
        self.table.update_item(Key={"pk": self._pk(debate_id), "sk": "META"},
                               UpdateExpression="SET " + ", ".join(sets),
                               ExpressionAttributeNames=names, ExpressionAttributeValues=values)

    def next_seq(self, debate_id):
        r = self.table.update_item(Key={"pk": self._pk(debate_id), "sk": "META"},
                                   UpdateExpression="ADD audit_seq :one",
                                   ExpressionAttributeValues={":one": 1}, ReturnValues="UPDATED_NEW")
        return int(r["Attributes"]["audit_seq"])


def _plain(v):
    from decimal import Decimal
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, str) and v[:1] in "[{":
        try:
            return json.loads(v)
        except ValueError:
            return v
    return v


_default = None


def default_store() -> BaseStore:
    global _default
    if _default is None:
        _default = DynamoStore()
    return _default
