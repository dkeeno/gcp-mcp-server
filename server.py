#!/usr/bin/env python3
"""
GCP MCP Server
Provides tools for creating and managing GCP resources using google-cloud Python client libraries.
Credentials: set GOOGLE_APPLICATION_CREDENTIALS to a service account JSON path,
or use Application Default Credentials (gcloud auth application-default login).
"""

import asyncio
import json
import warnings
warnings.filterwarnings("ignore", category=FutureWarning)
import os
import time
from typing import Any

import google.auth
import google.auth.transport.requests
from google.cloud import compute_v1, storage, container_v1
from google.api_core.exceptions import GoogleAPICallError, NotFound

from mcp.server import Server
from mcp.types import Tool, TextContent
import mcp.server.stdio

server = Server("gcp-mcp-server")

# ── helpers ────────────────────────────────────────────────────────────────────

def _project() -> str:
    project = os.environ.get("GOOGLE_PROJECT") or os.environ.get("GCLOUD_PROJECT")
    if not project:
        try:
            credentials, project = google.auth.default()
        except Exception:
            pass
    if not project:
        raise ValueError(
            "GCP project not set. Export GOOGLE_PROJECT=<your-project-id> "
            "or configure Application Default Credentials."
        )
    return project


def _ok(data: dict) -> list[TextContent]:
    return [TextContent(type="text", text=json.dumps(data, indent=2, default=str))]


def _err(e: Exception) -> list[TextContent]:
    return [TextContent(type="text", text=json.dumps({"error": str(e)}, indent=2))]


# ── tool definitions ───────────────────────────────────────────────────────────

@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="create_gce_instance",
            description="Create a Compute Engine VM instance",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string", "description": "GCP project ID (uses GOOGLE_PROJECT env if omitted)"},
                    "zone": {"type": "string", "description": "Zone (e.g., us-central1-a)"},
                    "instance_name": {"type": "string", "description": "Instance name"},
                    "machine_type": {"type": "string", "description": "Machine type (e.g., e2-micro)", "default": "e2-micro"},
                    "image_family": {"type": "string", "description": "Image family (e.g., debian-12)", "default": "debian-12"},
                    "image_project": {"type": "string", "description": "Image project (e.g., debian-cloud)", "default": "debian-cloud"},
                    "disk_size_gb": {"type": "integer", "description": "Boot disk size in GB", "default": 20},
                    "network": {"type": "string", "description": "VPC network name (default: default)", "default": "default"},
                    "subnetwork": {"type": "string", "description": "Subnetwork name (optional)"},
                    "external_ip": {"type": "boolean", "description": "Assign external IP", "default": True},
                    "tags": {"type": "array", "items": {"type": "string"}, "description": "Network tags"},
                    "labels": {"type": "object", "description": "Resource labels"},
                    "startup_script": {"type": "string", "description": "Startup script content (optional)"}
                },
                "required": ["zone", "instance_name"]
            }
        ),
        Tool(
            name="list_gce_instances",
            description="List Compute Engine VM instances in a zone",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "zone": {"type": "string", "description": "Zone (e.g., us-central1-a). Use 'all' for all zones."}
                },
                "required": ["zone"]
            }
        ),
        Tool(
            name="stop_gce_instance",
            description="Stop a Compute Engine VM instance",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "zone": {"type": "string"},
                    "instance_name": {"type": "string"}
                },
                "required": ["zone", "instance_name"]
            }
        ),
        Tool(
            name="start_gce_instance",
            description="Start a stopped Compute Engine VM instance",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "zone": {"type": "string"},
                    "instance_name": {"type": "string"}
                },
                "required": ["zone", "instance_name"]
            }
        ),
        Tool(
            name="delete_gce_instance",
            description="Delete a Compute Engine VM instance",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "zone": {"type": "string"},
                    "instance_name": {"type": "string"}
                },
                "required": ["zone", "instance_name"]
            }
        ),
        Tool(
            name="create_gcs_bucket",
            description="Create a Google Cloud Storage bucket",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "bucket_name": {"type": "string", "description": "Globally unique bucket name"},
                    "location": {"type": "string", "description": "Location (e.g., US, EU, us-central1)", "default": "US"},
                    "storage_class": {
                        "type": "string",
                        "description": "Storage class",
                        "enum": ["STANDARD", "NEARLINE", "COLDLINE", "ARCHIVE"],
                        "default": "STANDARD"
                    },
                    "versioning": {"type": "boolean", "description": "Enable object versioning", "default": False},
                    "uniform_bucket_access": {"type": "boolean", "description": "Enable uniform bucket-level access", "default": True},
                    "labels": {"type": "object", "description": "Resource labels"}
                },
                "required": ["bucket_name"]
            }
        ),
        Tool(
            name="list_gcs_buckets",
            description="List GCS buckets in a project",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"}
                }
            }
        ),
        Tool(
            name="delete_gcs_bucket",
            description="Delete a GCS bucket (must be empty)",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "bucket_name": {"type": "string"},
                    "force": {"type": "boolean", "description": "Delete all objects first", "default": False}
                },
                "required": ["bucket_name"]
            }
        ),
        Tool(
            name="create_vpc_network",
            description="Create a VPC network",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "network_name": {"type": "string", "description": "VPC network name"},
                    "auto_create_subnetworks": {"type": "boolean", "description": "Auto-create subnets in each region", "default": False},
                    "description": {"type": "string"}
                },
                "required": ["network_name"]
            }
        ),
        Tool(
            name="create_subnet",
            description="Create a subnet inside a VPC network",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "region": {"type": "string", "description": "Region (e.g., us-central1)"},
                    "subnet_name": {"type": "string"},
                    "network_name": {"type": "string", "description": "Parent VPC network name"},
                    "ip_cidr_range": {"type": "string", "description": "CIDR range (e.g., 10.0.0.0/24)"},
                    "private_google_access": {"type": "boolean", "description": "Enable Private Google Access", "default": True},
                    "description": {"type": "string"}
                },
                "required": ["region", "subnet_name", "network_name", "ip_cidr_range"]
            }
        ),
        Tool(
            name="list_vpc_networks",
            description="List VPC networks in a project",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"}
                }
            }
        ),
        Tool(
            name="create_firewall_rule",
            description="Create a VPC firewall rule",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "rule_name": {"type": "string", "description": "Firewall rule name"},
                    "network_name": {"type": "string", "description": "VPC network name", "default": "default"},
                    "direction": {"type": "string", "enum": ["INGRESS", "EGRESS"], "default": "INGRESS"},
                    "action": {"type": "string", "enum": ["allow", "deny"], "default": "allow"},
                    "priority": {"type": "integer", "description": "Priority (100-65534)", "default": 1000},
                    "source_ranges": {"type": "array", "items": {"type": "string"}, "description": "Source CIDR ranges"},
                    "target_tags": {"type": "array", "items": {"type": "string"}, "description": "Target network tags"},
                    "protocols_ports": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "protocol": {"type": "string"},
                                "ports": {"type": "array", "items": {"type": "string"}}
                            }
                        },
                        "description": "e.g. [{\"protocol\":\"tcp\",\"ports\":[\"80\",\"443\"]}]"
                    }
                },
                "required": ["rule_name", "protocols_ports"]
            }
        ),
        Tool(
            name="create_gke_cluster",
            description="Create a GKE (Google Kubernetes Engine) cluster",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "cluster_name": {"type": "string"},
                    "zone": {"type": "string", "description": "Zone (e.g., us-central1-a) — use region for regional cluster"},
                    "region": {"type": "string", "description": "Region for a regional cluster (e.g., us-central1)"},
                    "node_count": {"type": "integer", "description": "Initial node count per zone", "default": 1},
                    "machine_type": {"type": "string", "description": "Node machine type", "default": "e2-medium"},
                    "disk_size_gb": {"type": "integer", "description": "Node disk size in GB", "default": 50},
                    "kubernetes_version": {"type": "string", "description": "GKE version (e.g., 1.29, or 'latest')"},
                    "network": {"type": "string", "description": "VPC network name", "default": "default"},
                    "subnetwork": {"type": "string", "description": "Subnet name"},
                    "enable_autopilot": {"type": "boolean", "description": "Use Autopilot mode", "default": False}
                },
                "required": ["cluster_name"]
            }
        ),
        Tool(
            name="list_gke_clusters",
            description="List GKE clusters in a project",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "zone": {"type": "string", "description": "Zone or region. Use '-' for all.", "default": "-"}
                }
            }
        ),
        Tool(
            name="describe_gke_cluster",
            description="Get detailed information about a GKE cluster",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "cluster_name": {"type": "string"},
                    "zone": {"type": "string", "description": "Zone or region where the cluster lives", "default": "-"}
                },
                "required": ["cluster_name"]
            }
        ),
        Tool(
            name="list_gcp_regions",
            description="List available GCP regions and zones",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "filter": {"type": "string", "description": "Optional filter string (e.g., 'us-')"}
                }
            }
        ),
        Tool(
            name="describe_gcp_resource",
            description="Describe a GCP resource (instance, bucket, network, cluster)",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"},
                    "resource_type": {
                        "type": "string",
                        "enum": ["instance", "bucket", "network", "subnet", "firewall", "gke_cluster"],
                        "description": "Resource type"
                    },
                    "resource_name": {"type": "string"},
                    "zone": {"type": "string", "description": "Zone (required for instance)"},
                    "region": {"type": "string", "description": "Region (required for subnet)"}
                },
                "required": ["resource_type", "resource_name"]
            }
        ),
        Tool(
            name="get_gcp_project_info",
            description="Get current GCP project info and confirm credentials are working",
            inputSchema={
                "type": "object",
                "properties": {
                    "project": {"type": "string"}
                }
            }
        ),
    ]


# ── tool handlers ──────────────────────────────────────────────────────────────

@server.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
    try:
        project = arguments.get("project") or _project()
    except ValueError as e:
        project = None  # some tools don't need a project

    try:
        if name == "create_gce_instance":
            return await _create_gce_instance(project, arguments)
        elif name == "list_gce_instances":
            return await _list_gce_instances(project, arguments)
        elif name == "stop_gce_instance":
            return await _stop_gce_instance(project, arguments)
        elif name == "start_gce_instance":
            return await _start_gce_instance(project, arguments)
        elif name == "delete_gce_instance":
            return await _delete_gce_instance(project, arguments)
        elif name == "create_gcs_bucket":
            return await _create_gcs_bucket(project, arguments)
        elif name == "list_gcs_buckets":
            return await _list_gcs_buckets(project, arguments)
        elif name == "delete_gcs_bucket":
            return await _delete_gcs_bucket(project, arguments)
        elif name == "create_vpc_network":
            return await _create_vpc_network(project, arguments)
        elif name == "create_subnet":
            return await _create_subnet(project, arguments)
        elif name == "list_vpc_networks":
            return await _list_vpc_networks(project, arguments)
        elif name == "create_firewall_rule":
            return await _create_firewall_rule(project, arguments)
        elif name == "create_gke_cluster":
            return await _create_gke_cluster(project, arguments)
        elif name == "list_gke_clusters":
            return await _list_gke_clusters(project, arguments)
        elif name == "describe_gke_cluster":
            return await _describe_gke_cluster(project, arguments)
        elif name == "list_gcp_regions":
            return await _list_gcp_regions(project, arguments)
        elif name == "describe_gcp_resource":
            return await _describe_gcp_resource(project, arguments)
        elif name == "get_gcp_project_info":
            return await _get_gcp_project_info(project, arguments)
        else:
            return _err(ValueError(f"Unknown tool: {name}"))
    except Exception as e:
        return _err(e)


# ── Compute Engine ─────────────────────────────────────────────────────────────

async def _create_gce_instance(project: str, args: dict) -> list[TextContent]:
    client = compute_v1.InstancesClient()
    zone = args["zone"]
    name = args["instance_name"]
    machine_type = args.get("machine_type", "e2-micro")
    image_family = args.get("image_family", "debian-12")
    image_project = args.get("image_project", "debian-cloud")
    disk_size_gb = args.get("disk_size_gb", 20)
    network = args.get("network", "default")

    # Resolve latest image
    images_client = compute_v1.ImagesClient()
    image = images_client.get_from_family(project=image_project, family=image_family)
    image_link = image.self_link

    disk = compute_v1.AttachedDisk(
        boot=True,
        auto_delete=True,
        initialize_params=compute_v1.AttachedDiskInitializeParams(
            source_image=image_link,
            disk_size_gb=disk_size_gb,
        ),
    )

    # Network interface
    network_interface = compute_v1.NetworkInterface(
        network=f"projects/{project}/global/networks/{network}",
    )
    if args.get("subnetwork"):
        region = zone.rsplit("-", 1)[0]
        network_interface.subnetwork = (
            f"projects/{project}/regions/{region}/subnetworks/{args['subnetwork']}"
        )
    if args.get("external_ip", True):
        network_interface.access_configs = [
            compute_v1.AccessConfig(name="External NAT", type_="ONE_TO_ONE_NAT")
        ]

    instance = compute_v1.Instance(
        name=name,
        machine_type=f"zones/{zone}/machineTypes/{machine_type}",
        disks=[disk],
        network_interfaces=[network_interface],
    )

    if args.get("tags"):
        instance.tags = compute_v1.Tags(items=args["tags"])
    if args.get("labels"):
        instance.labels = args["labels"]
    if args.get("startup_script"):
        instance.metadata = compute_v1.Metadata(
            items=[compute_v1.Items(key="startup-script", value=args["startup_script"])]
        )

    operation = client.insert(project=project, zone=zone, instance_resource=instance)
    # Wait for completion (polling)
    ops_client = compute_v1.ZoneOperationsClient()
    while operation.status != compute_v1.Operation.Status.DONE:
        operation = ops_client.get(project=project, zone=zone, operation=operation.name)
        time.sleep(3)

    if operation.error:
        raise RuntimeError(f"Instance creation failed: {operation.error}")

    result = client.get(project=project, zone=zone, instance=name)
    return _ok({
        "status": "created",
        "name": result.name,
        "machine_type": machine_type,
        "zone": zone,
        "status_vm": result.status,
        "network_interfaces": [
            {
                "network": ni.network,
                "internal_ip": ni.network_i_p,
                "external_ip": ni.access_configs[0].nat_i_p if ni.access_configs else None,
            }
            for ni in result.network_interfaces
        ],
    })


async def _list_gce_instances(project: str, args: dict) -> list[TextContent]:
    zone = args["zone"]
    client = compute_v1.InstancesClient()
    instances = []
    if zone == "all":
        agg = client.aggregated_list(project=project)
        for _, scoped in agg:
            for inst in scoped.instances:
                instances.append(_instance_summary(inst))
    else:
        for inst in client.list(project=project, zone=zone):
            instances.append(_instance_summary(inst))
    return _ok({"instances": instances, "count": len(instances)})


def _instance_summary(inst) -> dict:
    external_ip = None
    internal_ip = None
    for ni in inst.network_interfaces:
        internal_ip = ni.network_i_p
        if ni.access_configs:
            external_ip = ni.access_configs[0].nat_i_p
    return {
        "name": inst.name,
        "status": inst.status,
        "machine_type": inst.machine_type.split("/")[-1],
        "zone": inst.zone.split("/")[-1] if inst.zone else None,
        "internal_ip": internal_ip,
        "external_ip": external_ip,
        "labels": dict(inst.labels),
        "tags": list(inst.tags.items),
    }


async def _stop_gce_instance(project: str, args: dict) -> list[TextContent]:
    client = compute_v1.InstancesClient()
    op = client.stop(project=project, zone=args["zone"], instance=args["instance_name"])
    return _ok({"status": "stop_requested", "operation": op.name})


async def _start_gce_instance(project: str, args: dict) -> list[TextContent]:
    client = compute_v1.InstancesClient()
    op = client.start(project=project, zone=args["zone"], instance=args["instance_name"])
    return _ok({"status": "start_requested", "operation": op.name})


async def _delete_gce_instance(project: str, args: dict) -> list[TextContent]:
    client = compute_v1.InstancesClient()
    op = client.delete(project=project, zone=args["zone"], instance=args["instance_name"])
    return _ok({"status": "delete_requested", "operation": op.name, "instance": args["instance_name"]})


# ── Cloud Storage ──────────────────────────────────────────────────────────────

async def _create_gcs_bucket(project: str, args: dict) -> list[TextContent]:
    client = storage.Client(project=project)
    bucket = client.bucket(args["bucket_name"])
    bucket.storage_class = args.get("storage_class", "STANDARD")
    if args.get("labels"):
        bucket.labels = args["labels"]

    created = client.create_bucket(
        bucket,
        location=args.get("location", "US"),
        project=project,
    )

    if args.get("versioning"):
        created.versioning_enabled = True
        created.patch()

    if args.get("uniform_bucket_access", True):
        created.iam_configuration.uniform_bucket_level_access_enabled = True
        created.patch()

    return _ok({
        "status": "created",
        "bucket_name": created.name,
        "location": created.location,
        "storage_class": created.storage_class,
        "versioning": created.versioning_enabled,
    })


async def _list_gcs_buckets(project: str, args: dict) -> list[TextContent]:
    client = storage.Client(project=project)
    buckets = [
        {"name": b.name, "location": b.location, "storage_class": b.storage_class, "labels": b.labels}
        for b in client.list_buckets(project=project)
    ]
    return _ok({"buckets": buckets, "count": len(buckets)})


async def _delete_gcs_bucket(project: str, args: dict) -> list[TextContent]:
    client = storage.Client(project=project)
    bucket = client.bucket(args["bucket_name"])
    if args.get("force"):
        bucket.delete(force=True)
    else:
        bucket.delete()
    return _ok({"status": "deleted", "bucket_name": args["bucket_name"]})


# ── VPC / Networking ───────────────────────────────────────────────────────────

async def _create_vpc_network(project: str, args: dict) -> list[TextContent]:
    client = compute_v1.NetworksClient()
    network = compute_v1.Network(
        name=args["network_name"],
        auto_create_subnetworks=args.get("auto_create_subnetworks", False),
        description=args.get("description", ""),
    )
    op = client.insert(project=project, network_resource=network)
    return _ok({"status": "created", "network_name": args["network_name"], "operation": op.name})


async def _create_subnet(project: str, args: dict) -> list[TextContent]:
    client = compute_v1.SubnetworksClient()
    region = args["region"]
    network_url = f"projects/{project}/global/networks/{args['network_name']}"
    subnet = compute_v1.Subnetwork(
        name=args["subnet_name"],
        network=network_url,
        ip_cidr_range=args["ip_cidr_range"],
        private_ip_google_access=args.get("private_google_access", True),
        description=args.get("description", ""),
        region=region,
    )
    op = client.insert(project=project, region=region, subnetwork_resource=subnet)
    return _ok({
        "status": "created",
        "subnet_name": args["subnet_name"],
        "network": args["network_name"],
        "cidr": args["ip_cidr_range"],
        "region": region,
        "operation": op.name,
    })


async def _list_vpc_networks(project: str, args: dict) -> list[TextContent]:
    client = compute_v1.NetworksClient()
    networks = [
        {
            "name": n.name,
            "auto_create_subnetworks": n.auto_create_subnetworks,
            "subnetworks": list(n.subnetworks),
            "description": n.description,
        }
        for n in client.list(project=project)
    ]
    return _ok({"networks": networks, "count": len(networks)})


async def _create_firewall_rule(project: str, args: dict) -> list[TextContent]:
    client = compute_v1.FirewallsClient()
    network = args.get("network_name", "default")
    network_url = f"projects/{project}/global/networks/{network}"
    action = args.get("action", "allow")

    allowed = []
    denied = []
    for pp in args.get("protocols_ports", []):
        rule = compute_v1.Allowed(I_p_protocol=pp["protocol"])
        if pp.get("ports"):
            rule.ports = pp["ports"]
        if action == "allow":
            allowed.append(rule)
        else:
            denied.append(compute_v1.Denied(I_p_protocol=pp["protocol"], ports=pp.get("ports", [])))

    fw = compute_v1.Firewall(
        name=args["rule_name"],
        network=network_url,
        direction=args.get("direction", "INGRESS"),
        priority=args.get("priority", 1000),
    )
    if allowed:
        fw.allowed = allowed
    if denied:
        fw.denied = denied
    if args.get("source_ranges"):
        fw.source_ranges = args["source_ranges"]
    if args.get("target_tags"):
        fw.target_tags = args["target_tags"]

    op = client.insert(project=project, firewall_resource=fw)
    return _ok({"status": "created", "rule_name": args["rule_name"], "operation": op.name})


# ── GKE ───────────────────────────────────────────────────────────────────────

async def _create_gke_cluster(project: str, args: dict) -> list[TextContent]:
    client = container_v1.ClusterManagerClient()
    cluster_name = args["cluster_name"]
    zone = args.get("zone")
    region = args.get("region")

    if args.get("enable_autopilot"):
        cluster = container_v1.Cluster(
            name=cluster_name,
            autopilot=container_v1.Autopilot(enabled=True),
            network=args.get("network", "default"),
        )
    else:
        node_config = container_v1.NodeConfig(
            machine_type=args.get("machine_type", "e2-medium"),
            disk_size_gb=args.get("disk_size_gb", 50),
            oauth_scopes=["https://www.googleapis.com/auth/cloud-platform"],
        )
        node_pool = container_v1.NodePool(
            name="default-pool",
            config=node_config,
            initial_node_count=args.get("node_count", 1),
        )
        cluster = container_v1.Cluster(
            name=cluster_name,
            node_pools=[node_pool],
            network=args.get("network", "default"),
        )
        if args.get("subnetwork"):
            cluster.subnetwork = args["subnetwork"]
        if args.get("kubernetes_version") and args["kubernetes_version"] != "latest":
            cluster.initial_cluster_version = args["kubernetes_version"]

    parent = f"projects/{project}/locations/{zone or region or '-'}"
    request = container_v1.CreateClusterRequest(parent=parent, cluster=cluster)
    op = client.create_cluster(request=request)
    return _ok({
        "status": "provisioning",
        "cluster_name": cluster_name,
        "operation": op.name,
        "location": zone or region,
    })


async def _list_gke_clusters(project: str, args: dict) -> list[TextContent]:
    client = container_v1.ClusterManagerClient()
    zone = args.get("zone", "-")
    parent = f"projects/{project}/locations/{zone}"
    response = client.list_clusters(parent=parent)
    clusters = [
        {
            "name": c.name,
            "status": c.status.name,
            "location": c.location,
            "node_count": c.current_node_count,
            "k8s_version": c.current_master_version,
            "endpoint": c.endpoint,
        }
        for c in response.clusters
    ]
    return _ok({"clusters": clusters, "count": len(clusters)})


async def _describe_gke_cluster(project: str, args: dict) -> list[TextContent]:
    client = container_v1.ClusterManagerClient()
    zone = args.get("zone", "-")
    name = f"projects/{project}/locations/{zone}/clusters/{args['cluster_name']}"
    cluster = client.get_cluster(name=name)
    return _ok({
        "name": cluster.name,
        "status": cluster.status.name,
        "location": cluster.location,
        "endpoint": cluster.endpoint,
        "node_count": cluster.current_node_count,
        "k8s_version": cluster.current_master_version,
        "network": cluster.network,
        "subnetwork": cluster.subnetwork,
        "node_pools": [
            {"name": np.name, "status": np.status.name, "node_count": np.initial_node_count}
            for np in cluster.node_pools
        ],
    })


# ── Regions / misc ─────────────────────────────────────────────────────────────

async def _list_gcp_regions(project: str, args: dict) -> list[TextContent]:
    client = compute_v1.RegionsClient()
    filter_str = args.get("filter", "")
    regions = []
    for r in client.list(project=project):
        if filter_str and filter_str not in r.name:
            continue
        regions.append({"name": r.name, "status": r.status, "zones": [z.split("/")[-1] for z in r.zones]})
    return _ok({"regions": regions, "count": len(regions)})


async def _describe_gcp_resource(project: str, args: dict) -> list[TextContent]:
    rtype = args["resource_type"]
    rname = args["resource_name"]

    if rtype == "instance":
        client = compute_v1.InstancesClient()
        zone = args.get("zone")
        if not zone:
            return _err(ValueError("zone required for instance"))
        inst = client.get(project=project, zone=zone, instance=rname)
        return _ok(_instance_summary(inst))

    elif rtype == "bucket":
        client = storage.Client(project=project)
        b = client.get_bucket(rname)
        return _ok({"name": b.name, "location": b.location, "storage_class": b.storage_class, "labels": b.labels})

    elif rtype == "network":
        client = compute_v1.NetworksClient()
        n = client.get(project=project, network=rname)
        return _ok({"name": n.name, "auto_create_subnetworks": n.auto_create_subnetworks, "subnetworks": list(n.subnetworks)})

    elif rtype == "subnet":
        client = compute_v1.SubnetworksClient()
        region = args.get("region")
        if not region:
            return _err(ValueError("region required for subnet"))
        s = client.get(project=project, region=region, subnetwork=rname)
        return _ok({"name": s.name, "cidr": s.ip_cidr_range, "region": s.region.split("/")[-1], "network": s.network.split("/")[-1]})

    elif rtype == "firewall":
        client = compute_v1.FirewallsClient()
        fw = client.get(project=project, firewall=rname)
        return _ok({"name": fw.name, "network": fw.network.split("/")[-1], "direction": fw.direction, "priority": fw.priority})

    elif rtype == "gke_cluster":
        return await _describe_gke_cluster(project, {"cluster_name": rname, "zone": args.get("zone", "-")})

    return _err(ValueError(f"Unknown resource_type: {rtype}"))


async def _get_gcp_project_info(project: str, args: dict) -> list[TextContent]:
    try:
        credentials, detected_project = google.auth.default()
        proj = project or detected_project
        # Try a cheap API call to verify credentials
        client = compute_v1.RegionsClient()
        regions = list(client.list(project=proj))
        return _ok({
            "project": proj,
            "credentials_type": type(credentials).__name__,
            "credentials_valid": True,
            "region_count": len(regions),
            "sample_regions": [r.name for r in regions[:5]],
        })
    except Exception as e:
        return _ok({
            "project": project,
            "credentials_valid": False,
            "error": str(e),
            "hint": "Run: gcloud auth application-default login  OR  set GOOGLE_APPLICATION_CREDENTIALS=/path/to/key.json",
        })


# ── entry point ────────────────────────────────────────────────────────────────

async def main():
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
