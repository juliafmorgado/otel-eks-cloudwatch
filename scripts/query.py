import os

import boto3
import requests
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

REGION = os.getenv("REGION", "us-west-2")
URL = f"https://monitoring.{REGION}.amazonaws.com/api/v1/query"
creds = boto3.Session(region_name=REGION).get_credentials().get_frozen_credentials()

QUERIES = [
    "demo_questions_prom_total",
    "process_cpu_seconds_total",
    "python_gc_collections_total",
    '{"demo.questions"}',
    "up",
]


def run(promql):
    body = "query=" + requests.utils.quote(promql)
    req = AWSRequest(method="POST", url=URL, data=body,
                     headers={"Content-Type": "application/x-www-form-urlencoded"})
    SigV4Auth(creds, "monitoring", REGION).add_auth(req)
    data = requests.post(URL, data=body, headers=dict(req.headers)).json()
    rows = []
    for series in data.get("data", {}).get("result", []):
        m = series["metric"]
        rows.append((m.get("@resource.service.name"), m.get("@resource.variant") or "-"))
    return sorted(set(rows), key=str)


for q in QUERIES:
    print(f"{q:32} {run(q)}")
