
import time
from datetime import datetime, timezone

from kubernetes.stream import stream

from controller.k8s import (
    get_deployment,
    get_pod_selector,
    get_ready_endpoint_count,
    get_ready_pods,
)


def get_container_status(pod, container_name):
    for status in pod.status.container_statuses or []:
        if status.name == container_name:
            return status

    raise RuntimeError(
        f"Container '{container_name}' not found in Pod "
        f"'{pod.metadata.name}'."
    )


def run_container_crash(
    core,
    apps,
    discovery,
    namespace="krlab",
    deployment_name="resilience-demo",
    service_name="resilience-demo",
    target_pod=None,
    container_name="api",
    timeout=90,
):
    deployment = get_deployment(
        apps,
        namespace,
        deployment_name,
    )

    desired_replicas = deployment.spec.replicas or 1
    selector = get_pod_selector(deployment)

    ready_pods = get_ready_pods(core, namespace, selector)
    endpoint_count = get_ready_endpoint_count(
        discovery,
        namespace,
        service_name,
    )

    if len(ready_pods) != desired_replicas:
        raise RuntimeError(
            f"Expected {desired_replicas} Ready Pods, "
            f"found {len(ready_pods)}."
        )

    if endpoint_count != desired_replicas:
        raise RuntimeError(
            f"Expected {desired_replicas} ready endpoints, "
            f"found {endpoint_count}."
        )

    if target_pod:
        pod = next(
            (
                item for item in ready_pods
                if item.metadata.name == target_pod
            ),
            None,
        )

        if pod is None:
            raise ValueError(
                f"Pod '{target_pod}' is not Ready."
            )
    else:
        pod = ready_pods[0]

    pod_name = pod.metadata.name
    pod_uid = pod.metadata.uid

    container_status = get_container_status(
        pod,
        container_name,
    )

    initial_restart_count = container_status.restart_count

    print("\n========== CONTAINER CRASH EXPERIMENT ==========")
    print(f"Namespace:          {namespace}")
    print(f"Pod:                {pod_name}")
    print(f"Container:          {container_name}")
    print(f"Initial restarts:   {initial_restart_count}")
    print(f"Ready endpoints:    {endpoint_count}")
    print("================================================\n")

    started_at = datetime.now(timezone.utc)
    start = time.monotonic()

    print("[INJECT] Sending SIGTERM to container PID 1...")

    stream(
        core.connect_get_namespaced_pod_exec,
        pod_name,
        namespace,
        container=container_name,
        command=["/bin/sh", "-c", "kill -TERM 1"],
        stderr=True,
        stdin=False,
        stdout=True,
        tty=False,
    )

    print("[MONITOR] Waiting for container restart and readiness...")

    recovered_pod = None
    latest_restart_count = initial_restart_count

    while time.monotonic() - start < timeout:
        try:
            current = core.read_namespaced_pod(
                name=pod_name,
                namespace=namespace,
            )

            if current.metadata.uid != pod_uid:
                raise RuntimeError(
                    "Pod was replaced during the experiment. "
                    "This experiment measures container restart, "
                    "not Pod replacement."
                )

            status = get_container_status(
                current,
                container_name,
            )

            latest_restart_count = status.restart_count

            if (
                latest_restart_count > initial_restart_count
                and any(
                    condition.type == "Ready"
                    and condition.status == "True"
                    for condition in current.status.conditions or []
                )
            ):
                recovered_pod = current
                break

        except Exception as exc:
            if isinstance(exc, RuntimeError):
                raise

        print(
            f"\r[MONITOR] Restart count: "
            f"{latest_restart_count} | "
            f"Waiting for Ready state...",
            end="",
            flush=True,
        )

        time.sleep(1)

    print()

    if recovered_pod is None:
        elapsed = time.monotonic() - start

        raise TimeoutError(
            f"Container did not restart and become Ready "
            f"within {timeout}s. "
            f"Last observed restart count: {latest_restart_count}. "
            f"Elapsed: {elapsed:.2f}s"
        )

    recovered_at = datetime.now(timezone.utc)
    recovery_seconds = time.monotonic() - start

    final_endpoints = get_ready_endpoint_count(
        discovery,
        namespace,
        service_name,
    )

    print("\n========== EXPERIMENT RESULT ==========")
    print("Result:              RECOVERED")
    print(f"Pod:                 {pod_name}")
    print(f"Container:           {container_name}")
    print(f"Restart count:       {initial_restart_count} -> {latest_restart_count}")
    print(f"Ready endpoints:     {final_endpoints}")
    print(f"Recovery time:       {recovery_seconds:.3f} seconds")
    print(f"Started at:          {started_at.isoformat()}")
    print(f"Recovered at:        {recovered_at.isoformat()}")
    print("=======================================\n")

    return {
        "experiment": "container-crash",
        "result": "recovered",
        "namespace": namespace,
        "pod": pod_name,
        "container": container_name,
        "initial_restart_count": initial_restart_count,
        "final_restart_count": latest_restart_count,
        "ready_endpoints": final_endpoints,
        "started_at": started_at.isoformat(),
        "recovered_at": recovered_at.isoformat(),
        "recovery_seconds": round(recovery_seconds, 3),
    }
