# GCP MCP Server

A Model Context Protocol (MCP) server that exposes Google Cloud Platform operations as typed tools — VPCs, subnets, GCE instances, GCS buckets, GKE clusters, and firewall rules — callable from any MCP client (Claude Code, etc.).

## Capabilities

- **Compute Engine:** create/list/start/stop/delete VM instances
- **Cloud Storage:** create/list/delete GCS buckets
- **Networking:** VPC networks, subnets, firewall rules
- **GKE:** list and inspect GKE clusters
- **Project info:** describe project, regions, zones

## Install

```bash
pip install -r requirements.txt
gcloud auth application-default login
```

Then add to your MCP client config:

```json
{
  "mcpServers": {
    "gcp": {
      "command": "python3",
      "args": ["/absolute/path/to/server.py"]
    }
  }
}
```

## Usage

In any MCP client, ask:
- "List all GCE instances in us-central1-a"
- "Create a GCS bucket named my-bucket-2026 in EU"
- "Show me the firewall rules in my-vpc"

## License

MIT — see [LICENSE](LICENSE).

## Support

See [SUPPORT.md](SUPPORT.md) for community + commercial support.
