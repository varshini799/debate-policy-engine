"""The debate engine: everything in this package is deployed to AWS Lambda.

Layers (each module only imports the ones below it):

    handlers   Lambda entry points (API + Step Functions tasks)
    agents     Pro/Con turn loop            judge    scoring, bias check, verdict      record  decision record
    evidence   lookup_evidence tool         prompts  system prompts                    tools   Bedrock tool specs
    schema     JSON Schema + cross-checks   llm      Bedrock client                    store   DynamoDB
    asl        the Step Functions definition (deployed by infra/stack.py, executed by tests/sfn_local.py)
    config     every limit
"""
