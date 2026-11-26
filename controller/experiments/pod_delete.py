
import time
from datetime import datetime, timezone

from controller.k8s import (
    get_deployment,
    get_pod_selector,
    get_ready_endpoint_count,
    get_ready_pods,
)


def run_pod_deletion(
    core,
    apps,
    discovery,
    namespace="krlab",
    deployment_name="resilience-demo",
    service_name="resilience-demo",
    target_pod=None,
    timeout=120,
):
    deployment = get_deployment(
        apps,
        namespace,
        deployment_name,
    )

    desired_replicas = deployment.spec.replicas or 1
    selector = get_pod_selector(deployment)

    ready_pods = get_ready_pods(
        core,
        namespace,
        selector,
    )

    endpoint_count = get_ready_endpoint_count(
        discovery,
        namespace,
        service_name,
    )

    if len(ready_pods) != desired_replicas:
        raise RuntimeError(
            f"Expected {desired_replicas} ready Pods, "
            f"but found {len(ready_pods)}. "
            "Cluster is not healthy enough for this experiment."
        )

    if endpoint_count != desired_replicas:
        raise RuntimeError(
            f"Expected {desired_replicas} ready endpoints, "
            f"but found {endpoint_count}."
        )

    if target_pod:
        selected_pod = next(
            (
                pod for pod in ready_pods
                if pod.metadata.name == target_pod
            ),
            None,
        )

        if selected_pod is None:
            raise ValueError(
                f"Pod '{target_pod}' is not currently Ready."
            )
    else:
        selected_pod = ready_pods[0]

    old_pod_name = selected_pod.metadata.name

    original_pod_names = {
        pod.metadata.name for pod in ready_pods
    }

    print("\n========== POD DELETION EXPERIMENT ==========")
    print(f"Namespace:         {namespace}")
    print(f"Deployment:        {deployment_name}")
    print(f"Target Pod:        {old_pod_name}")
    print(f"Desired replicas:  {desired_replicas}")
    print(f"Initial endpoints: {endpoint_count}")
    print("==============================================\n")

    started_at = datetime.now(timezone.utc)
    start = time.monotonic()

    print(f"[INJECT] Deleting Pod: {old_pod_name}")

    core.delete_namespaced_pod(
        name=old_pod_name,
        namespace=namespace,
    )

    print("[MONITOR] Waiting for replacement and recovery...")

    recovered_pods = []
    recovered_endpoints = 0

    while time.monotonic() - start < timeout:
        ready_pods = get_ready_pods(
            core,
            namespace,
            selector,
        )

        recovered_endpoints = get_ready_endpoint_count(
            discovery,
            namespace,
            service_name,
        )

        current_names = {
            pod.metadata.name for pod in ready_pods
        }

        replacement_created = bool(
            current_names - original_pod_names
        )

        if (
            len(ready_pods) >= desired_replicas
            and recovered_endpoints >= desired_replicas
            and replacement_created
        ):
            recovered_pods = ready_pods
            break

        print(
            f"\r[MONITOR] Ready Pods: {len(ready_pods)}/"
            f"{desired_replicas} | "
            f"Ready endpoints: {recovered_endpoints}/"
            f"{desired_replicas}",
            end="",
            flush=True,
        )

        time.sleep(1)

    print()

    if not recovered_pods:
        elapsed = time.monotonic() - start

        print("\n[FAILED] Recovery timeout.")
        print(f"Elapsed: {elapsed:.2f} seconds")

        raise TimeoutError(
            f"Workload did not recover within {timeout} seconds."
        )

    recovered_at = datetime.now(timezone.utc)
    recovery_seconds = time.monotonic() - start

    replacement_names = sorted(
        {
            pod.metadata.name
            for pod in recovered_pods
        } - original_pod_names
    )

    print("\n========== EXPERIMENT RESULT ==========")
    print("Result:              RECOVERED")
    print(f"Original Pod:        {old_pod_name}")
    print(f"Replacement Pod(s):  {', '.join(replacement_names)}")
    print(f"Ready Pods:          {len(recovered_pods)}")
    print(f"Ready endpoints:     {recovered_endpoints}")
    print(f"Started at:          {started_at.isoformat()}")
    print(f"Recovered at:        {recovered_at.isoformat()}")
    print(f"Recovery time:       {recovery_seconds:.3f} seconds")
    print("=======================================\n")

    return {
        "experiment": "pod-deletion",
        "result": "recovered",
        "namespace": namespace,
        "deployment": deployment_name,
        "deleted_pod": old_pod_name,
        "replacement_pods": replacement_names,
        "started_at": started_at.isoformat(),
        "recovered_at": recovered_at.isoformat(),
        "recovery_seconds": round(recovery_seconds, 3),
        "ready_pods": len(recovered_pods),
        "ready_endpoints": recovered_endpoints,
    }
