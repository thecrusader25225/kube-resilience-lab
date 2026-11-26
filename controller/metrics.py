
import os
import logging

from prometheus_client import CollectorRegistry, Gauge, push_to_gateway

logger = logging.getLogger(__name__)

PUSHGATEWAY_URL = os.getenv(
    "PUSHGATEWAY_URL",
    "http://localhost:9091",
)


def publish_experiment_result(result):
    """
    Publish the latest result for an experiment type and namespace.

    Detailed per-run data remains in the CLI JSON output.
    Prometheus receives only bounded, dashboard-friendly metrics.
    """
    experiment = result["experiment"]
    namespace = result.get("namespace", "krlab")

    registry = CollectorRegistry()

    labels = ["experiment", "namespace"]
    label_values = [experiment, namespace]

    def publish_gauge(name, documentation, value):
        metric = Gauge(
            name,
            documentation,
            labels,
            registry=registry,
        )
        metric.labels(*label_values).set(value)

    publish_gauge(
        "krlab_experiment_success",
        "Whether the latest experiment completed recovery successfully.",
        1 if result.get("result") == "recovered" else 0,
    )

    if "recovery_seconds" in result:
        publish_gauge(
            "krlab_experiment_recovery_seconds",
            "Recovery duration of the latest experiment, in seconds.",
            result["recovery_seconds"],
        )

    if "ready_pods" in result:
        publish_gauge(
            "krlab_experiment_ready_pods",
            "Ready Pods observed at experiment completion.",
            result["ready_pods"],
        )

    if "ready_endpoints" in result:
        publish_gauge(
            "krlab_experiment_ready_endpoints",
            "Ready Service endpoints observed at experiment completion.",
            result["ready_endpoints"],
        )

    if (
        "initial_restart_count" in result
        and "final_restart_count" in result
    ):
        publish_gauge(
            "krlab_experiment_restart_delta",
            "Container restart count increase during the latest experiment.",
            result["final_restart_count"] - result["initial_restart_count"],
        )

    try:
        push_to_gateway(
            PUSHGATEWAY_URL,
            job="krlab-experiments",
            grouping_key={
                "experiment": experiment,
                "namespace": namespace,
            },
            registry=registry,
        )
        print("[METRICS] Experiment metrics pushed to Prometheus.")
    except Exception as exc:
        # Monitoring failure should not turn a successful experiment
        # into a failed experiment.
        logger.warning("Could not publish experiment metrics: %s", exc)
        print(f"[WARNING] Metrics publication failed: {exc}")
