
import argparse
import json
import time

from kubernetes import watch
from kubernetes.client.exceptions import ApiException

from controller.k8s import (
    get_clients,
    get_deployment,
    get_pod_selector,
    get_ready_endpoint_count,
    get_ready_pods,
)

from controller.experiments.pod_delete import run_pod_deletion
from controller.experiments.container_crash import run_container_crash
from controller.experiments.readiness_failure import run_readiness_failure
from controller.experiments.node_drain import run_node_drain
from controller.metrics import publish_experiment_result

def show_status(core, apps, discovery, namespace, deployment_name, service_name):
    deployment = get_deployment(
        apps,
        namespace,
        deployment_name,
    )

    selector = get_pod_selector(deployment)
    pods = get_ready_pods(core, namespace, selector)

    endpoints = get_ready_endpoint_count(
        discovery,
        namespace,
        service_name,
    )

    desired = deployment.spec.replicas or 1

    print(f"\nNamespace: {namespace}")
    print(f"Deployment: {deployment_name}")
    print(f"Desired replicas: {desired}")
    print(f"Ready Pods: {len(pods)}/{desired}")
    print(f"Ready endpoints: {endpoints}/{desired}\n")

    for pod in pods:
        print(
            f"{pod.metadata.name:45} "
            f"{pod.status.phase:10} "
            f"{pod.spec.node_name}"
        )


def watch_events(core, namespace):
    print(f"Watching Kubernetes events in namespace '{namespace}'...")
    print("Press Ctrl+C to stop.\n")

    while True:
        watcher = watch.Watch()

        try:
            for event in watcher.stream(
                core.list_namespaced_event,
                namespace=namespace,
                timeout_seconds=30,
            ):
                event_type = event["type"]
                obj = event["object"]

                timestamp = (
                    obj.event_time
                    or obj.last_timestamp
                    or obj.metadata.creation_timestamp
                )

                involved = obj.involved_object

                print(
                    f"[{timestamp}] "
                    f"{event_type} "
                    f"{obj.type or 'UNKNOWN'} "
                    f"{obj.reason or 'Unknown'} "
                    f"{involved.kind}/{involved.name}: "
                    f"{obj.message or ''}"
                )

        except KeyboardInterrupt:
            print("\nStopped event watcher.")
            return

        except ApiException as exc:
            print(f"Kubernetes API error: {exc}")
            time.sleep(2)

        finally:
            watcher.stop()


def main():
    parser = argparse.ArgumentParser(
        description="KubeResilience Lab experiment controller"
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    status_parser = subparsers.add_parser(
        "status",
        help="Show workload health",
    )

    delete_parser = subparsers.add_parser(
        "delete-pod",
        help="Delete a Pod and measure recovery",
    )

    crash_parser = subparsers.add_parser(
        "crash-container",
        help="Terminate a container and measure restart recovery",
    )

    readiness_parser = subparsers.add_parser(
        "readiness-failure",
        help="Inject readiness failure and measure endpoint changes",
    )

    drain_parser = subparsers.add_parser(
        "drain-node",
        help="Simulate worker disruption using a PDB-protected eviction",
    )

    events_parser = subparsers.add_parser(
        "events",
        help="Watch Kubernetes events",
    )

    for command_parser in (
        status_parser,
        delete_parser,
        crash_parser,
        readiness_parser,
        drain_parser,
    ):
        command_parser.add_argument(
            "--namespace",
            default="krlab",
        )

        command_parser.add_argument(
            "--deployment",
            default="resilience-demo",
        )

        command_parser.add_argument(
            "--service",
            default="resilience-demo",
        )

    delete_parser.add_argument("--target-pod", default=None)
    delete_parser.add_argument("--timeout", type=int, default=120)

    crash_parser.add_argument("--target-pod", default=None)
    crash_parser.add_argument("--container", default="api")
    crash_parser.add_argument("--timeout", type=int, default=90)

    readiness_parser.add_argument("--target-pod", default=None)
    readiness_parser.add_argument("--timeout", type=int, default=60)
    readiness_parser.add_argument("--container", default="api")

    drain_parser.add_argument(
        "--target-node",
        default=None,
        help="Worker node to disrupt; defaults to the first eligible worker",
    )
    drain_parser.add_argument(
        "--timeout",
        type=int,
        default=180,
    )

    events_parser.add_argument(
        "--namespace",
        default="krlab",
    )

    args = parser.parse_args()

    try:
        clients = get_clients()

        core = clients["core"]
        apps = clients["apps"]
        discovery = clients["discovery"]

        if args.command == "status":
            show_status(
                core,
                apps,
                discovery,
                args.namespace,
                args.deployment,
                args.service,
            )

        elif args.command == "delete-pod":
            result = run_pod_deletion(
                core=core,
                apps=apps,
                discovery=discovery,
                namespace=args.namespace,
                deployment_name=args.deployment,
                service_name=args.service,
                target_pod=args.target_pod,
                timeout=args.timeout,
            )
            publish_experiment_result(result)
            print(json.dumps(result, indent=2))

        elif args.command == "crash-container":
            result = run_container_crash(
                core=core,
                apps=apps,
                discovery=discovery,
                namespace=args.namespace,
                deployment_name=args.deployment,
                service_name=args.service,
                target_pod=args.target_pod,
                container_name=args.container,
                timeout=args.timeout,
            )
            publish_experiment_result(result)
            print(json.dumps(result, indent=2))

        elif args.command == "readiness-failure":
            result = run_readiness_failure(
                core=core,
                apps=apps,
                discovery=discovery,
                namespace=args.namespace,
                deployment_name=args.deployment,
                service_name=args.service,
                target_pod=args.target_pod,
                container_name=args.container,
                timeout=args.timeout,
            )
            publish_experiment_result(result)
            print(json.dumps(result, indent=2))

        elif args.command == "drain-node":
            result = run_node_drain(
                core=core,
                apps=apps,
                discovery=discovery,
                namespace=args.namespace,
                deployment_name=args.deployment,
                service_name=args.service,
                target_node=args.target_node,
                timeout=args.timeout,
            )
            publish_experiment_result(result)
            print(json.dumps(result, indent=2))

        elif args.command == "events":
            watch_events(core, args.namespace)

    except ApiException as exc:
        print(f"Kubernetes API error: {exc}")
        raise SystemExit(1)

    except (RuntimeError, ValueError, TimeoutError) as exc:
        print(f"Experiment failed: {exc}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
