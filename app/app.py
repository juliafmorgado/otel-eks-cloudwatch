"""Small demo app: asks a Bedrock model a question every few seconds.

It produces three kinds of telemetry so we can compare two ways to ship them to CloudWatch:
  1. Traces: one span per question (our own) with the Bedrock call as a child span
     (created by opentelemetry-instrumentation-botocore, GenAI semantic conventions).
  2. Metrics pushed over OTLP: a counter and a histogram made with the OTel SDK.
  3. A Prometheus counter on :8000/metrics, to be scraped (PodMonitor or Collector).
"""
import os
import random
import time

import boto3
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.botocore import BotocoreInstrumentor
from opentelemetry.logs import SeverityNumber, set_logger_provider
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import Counter, start_http_server

SERVICE = os.getenv("OTEL_SERVICE_NAME", "bedrock-demo")
MODEL_ID = os.getenv("MODEL_ID", "us.amazon.nova-micro-v1:0")
REGION = os.getenv("AWS_REGION", "us-west-2")
PAUSE = float(os.getenv("PAUSE_SECONDS", "15"))
# Standard OTel variable. The SDK adds /v1/traces and /v1/metrics itself.
# Example: http://cloudwatch-agent.amazon-cloudwatch:4318
ENDPOINT = os.environ["OTEL_EXPORTER_OTLP_ENDPOINT"]

resource = Resource.create({"service.name": SERVICE})

tracer_provider = TracerProvider(resource=resource)
tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{ENDPOINT}/v1/traces")))
trace.set_tracer_provider(tracer_provider)

reader = PeriodicExportingMetricReader(
    OTLPMetricExporter(endpoint=f"{ENDPOINT}/v1/metrics"), export_interval_millis=15000
)
metrics.set_meter_provider(MeterProvider(resource=resource, metric_readers=[reader]))

# Logs go over OTLP too. A log written inside a span carries that span's trace_id and span_id.
logger_provider = LoggerProvider(resource=resource)
logger_provider.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter(endpoint=f"{ENDPOINT}/v1/logs")))
set_logger_provider(logger_provider)
log = logger_provider.get_logger("bedrock-demo")


def emit(level, text):
    """Send one log record. Inside a span, it carries that span's trace_id and span_id."""
    log.emit(body=text, severity_number=level, severity_text=level.name)

# Adds a span for every Bedrock call, with gen_ai.* attributes.
BotocoreInstrumentor().instrument(tracer_provider=tracer_provider)

tracer = trace.get_tracer("bedrock-demo")
meter = metrics.get_meter("bedrock-demo")
sdk_questions = meter.create_counter("demo.questions", unit="1", description="Questions asked (OTel SDK counter)")
latency = meter.create_histogram("demo.answer.duration", unit="s", description="Time to get an answer")
prom_questions = Counter("demo_questions_prom", "Questions asked (Prometheus client counter)")

QUESTIONS = [
    "What is a Kubernetes pod? Answer in one sentence.",
    "What is OpenTelemetry? Answer in one sentence.",
    "What is a trace? Answer in one sentence.",
    "What does a Collector do? Answer in one sentence.",
]

client = boto3.client("bedrock-runtime", region_name=REGION)
start_http_server(8000)

while True:
    question = random.choice(QUESTIONS)
    start = time.time()
    with tracer.start_as_current_span("ask") as span:
        span.set_attribute("demo.question", question)
        try:
            client.converse(
                modelId=MODEL_ID,
                messages=[{"role": "user", "content": [{"text": question}]}],
                inferenceConfig={"maxTokens": 60},
            )
            outcome = "ok"
            emit(SeverityNumber.INFO, "answered question in %.2fs" % (time.time() - start))
        except Exception as exc:  # keep the demo running, record the failure
            span.record_exception(exc)
            emit(SeverityNumber.ERROR, "bedrock call failed: %s" % exc)
            outcome = "error"
    sdk_questions.add(1, {"outcome": outcome})
    prom_questions.inc()
    latency.record(time.time() - start, {"outcome": outcome})
    time.sleep(PAUSE)
