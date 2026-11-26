
import time
from datetime import datetime, timezone

from kubernetes import client
from kubernetes.client.exceptions import ApiException

from controller.k8s import (
    get_deployment,
    get_pod_selector,
    get_ready_endpoint_count,
    get_ready_pods,
)


def is_control_plane(node):
    labels = node.metadata.labels or {}
    return "node-role.kubernetes.io/control-plane" in labels


def wait_for_state(
    core,
    discovery,
    namespace,
    selector,
    service_name,
    desired_replicas,
    timeout,
    initial_pod_names,
):
    start = time.monotonic()

    while time.monotonic() - start < timeout:
        ready_pods = get_ready_pods(core, namespace, selector)
        endpoints = get_ready_endpoint_count(
            discovery,
            namespace,
            service_name,
        )

        replacement = next(
            (
                pod for pod in ready_pods
                if pod.metadata.name not in initial_pod_names
            ),
            None,
        )
        

        if (
            len(ready_pods) >= desired_replicas
            and endpoints >= desired_replicas
            and replacement is not None
        ):
            return replacement, endpoints

        print(
            f"\r[MONITOR] Ready Pods: "
            f"{len(ready_pods)}/{desired_replicas} | "
            f"Endpoints: {endpoints}/{desired_replicas}",
            end="",
            flush=True,
        )
        time.sleep(1)

    print()
    raise TimeoutError(
        f"Workload did not recover to {desired_replicas} replicas "
        f"within {timeout}s."
    )


def run_node_drain(
    core,
    apps,
    discovery,
    namespace="krlab",
    deployment_name="resilience-demo",
    service_name="resilience-demo",
    target_node=None,
    timeout=180,
):
    policy = client.PolicyV1Api()

    deployment = get_deployment(
        apps,
        namespace,
        deployment_name,
    )

    desired = deployment.spec.replicas or 1
    selector = get_pod_selector(deployment)

    ready_pods = get_ready_pods(core, namespace, selector)
    initial_endpoints = get_ready_endpoint_count(
        discovery,
        namespace,
        service_name,
    )

    if len(ready_pods) != desired or initial_endpoints != desired:
        raise RuntimeError(
            "Workload is not fully healthy. "
            f"Ready Pods: {len(ready_pods)}/{desired}; "
            f"endpoints: {initial_endpoints}/{desired}."
        )

    pdb_name = f"{deployment_name}-pdb"

    pdb = policy.read_namespaced_pod_disruption_budget(
        name=pdb_name,
        namespace=namespace,
    )

    allowed = pdb.status.disruptions_allowed or 0

    if allowed < 1:
        raise RuntimeError(
            f"PDB '{pdb_name}' does not allow an eviction."
        )

    candidates = []

    for pod in ready_pods:
        node = core.read_node(pod.spec.node_name)

        if (
            not is_control_plane(node)
            and not node.spec.unschedulable
            and (target_node is None or pod.spec.node_name == target_node)
        ):
            candidates.append(pod)

    candidates.sort(key=lambda pod: pod.spec.node_name)

    if not candidates:
        raise RuntimeError(
            "No eligible Ready application Pod found on an available worker."
        )

    target_pod = candidates[0]
    pod_name = target_pod.metadata.name
    node_name = target_pod.spec.node_name

    print("\n========== NODE DRAIN EXPERIMENT ==========")
    print(f"Namespace:          {namespace}")
    print(f"Target node:        {node_name}")
    print(f"Target Pod:         {pod_name}")
    print(f"Initial endpoints:  {initial_endpoints}")
    print(f"PDB allowed:        {allowed}")
    print("===========================================\n")

    started_at = datetime.now(timezone.utc)
    start = time.monotonic()
    cordoned = False
    initial_pod_names = {
    pod.metadata.name for pod in ready_pods
    }

    try:
        print(f"[CORDON] Marking {node_name} unschedulable...")

        core.patch_node(
            name=node_name,
            body={"spec": {"unschedulable": True}},
        )
        cordoned = True

        print(f"[EVICT] Requesting eviction of {pod_name}...")

        eviction = client.V1Eviction(
            metadata=client.V1ObjectMeta(
                name=pod_name,
                namespace=namespace,
            ),
            delete_options=client.V1DeleteOptions(
                grace_period_seconds=10,
            ),
        )

        try:
            core.create_namespaced_pod_eviction(
                name=pod_name,
                namespace=namespace,
                body=eviction,
            )
        except ApiException as exc:
            if exc.status == 429:
                raise RuntimeError(
                    "Kubernetes rejected the eviction because the "
                    "PodDisruptionBudget would be violated."
                ) from exc
            raise

        print("[MONITOR] Waiting for eviction and endpoint reduction...")

        phase_start = time.monotonic()

        while time.monotonic() - phase_start < timeout:
            current_pods = get_ready_pods(
                core,
                namespace,
                selector,
            )
            endpoints = get_ready_endpoint_count(
                discovery,
                namespace,
                service_name,
            )

            old_pod_ready = any(
                pod.metadata.name == pod_name
                for pod in current_pods
            )

            if not old_pod_ready and endpoints >= desired - 1:
                break

            print(
                f"\r[MONITOR] Ready Pods: {len(current_pods)} | "
                f"Endpoints: {endpoints}",
                end="",
                flush=True,
            )
            time.sleep(1)
        else:
            raise TimeoutError(
                "Evicted Pod did not leave the Ready set "
                "within the timeout."
            )

        print()
        endpoint_reduced_at = datetime.now(timezone.utc)
        endpoints_after_eviction = endpoints

        print(
            f"[VERIFY] Worker disruption preserved at least "
            f"{desired - 1} ready endpoints."
        )

        print(f"[UNCORDON] Restoring scheduling on {node_name}...")

        core.patch_node(
            name=node_name,
            body={"spec": {"unschedulable": False}},
        )
        cordoned = False

        print("[MONITOR] Waiting for full replica recovery...")

        replacement, final_endpoints = wait_for_state(
            core=core,
            discovery=discovery,
            namespace=namespace,
            selector=selector,
            service_name=service_name,
            desired_replicas=desired,
            timeout=timeout,
            initial_pod_names=initial_pod_names,
        )

        recovered_at = datetime.now(timezone.utc)

        result = {
            "experiment": "node-drain",
            "result": "recovered",
            "namespace": namespace,
            "node": node_name,
            "evicted_pod": pod_name,
            "replacement_pod": replacement.metadata.name,
            "replacement_node": replacement.spec.node_name,
            "initial_endpoints": initial_endpoints,
            "endpoints_after_eviction": endpoints,
            "final_ready_endpoints": final_endpoints,
            "started_at": started_at.isoformat(),
            "endpoint_reduced_at": endpoint_reduced_at.isoformat(),
            "recovered_at": recovered_at.isoformat(),
            "recovery_seconds": round(
                time.monotonic() - start,
                3,
            ),
        }

        print("\n========== EXPERIMENT RESULT ==========")
        print("Result:             RECOVERED")
        print(f"Worker:             {node_name}")
        print(f"Evicted Pod:        {pod_name}")
        print(f"Replacement Pod:    {replacement.metadata.name}")
        print(f"Replacement node:   {replacement.spec.node_name}")
        print(f"Ready endpoints:    {final_endpoints}")
        print(
            f"Recovery time:      "
            f"{result['recovery_seconds']:.3f}s"
        )
        print("=======================================\n")

        return result

    finally:
        if cordoned:
            print(
                f"\n[UNCORDON] Ensuring {node_name} "
                "is schedulable again..."
            )
            core.patch_node(
                name=node_name,
                body={"spec": {"unschedulable": False}},
            )
