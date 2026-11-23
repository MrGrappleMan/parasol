# Kubo IPFS for Umbrel

A self-hosted [Kubo](https://github.com/ipfs/kubo) node - the reference implementation of [IPFS](https://ipfs.tech/), a peer-to-peer network for storing and sharing content-addressed data. Includes the official WebUI for managing peers, pinning and browsing content, and monitoring bandwidth and repository usage.

## Ports

| Purpose | Port | Exposure |
| --- | ---: | --- |
| WebUI + RPC API | `5001` | Umbrel SSO only (`app_proxy`) |
| Swarm (P2P) | `4001` (tcp+udp) | Published directly to host |
| HTTP Gateway | `8395` (container `8080`) | Published directly to host |

The API port is **never directly published to external hosts** - `app_proxy` reaches it over the internal Docker network with Umbrel authentication protecting administrative actions.

The Gateway serves IPFS content over plain HTTP at `http://umbrel.local:8395/ipfs/<CID>`. It is published on host port `8395` to avoid clashing with other apps using `8080`.

## Persistence

- `${APP_DATA_DIR}/data/ipfs` → `/data/ipfs` - the entire Kubo repository: config, keys, and block datastore.

  **Note:** IPFS content is stored in a content-addressed block store (`flatfs`/`badger`), not as standard browseable files. It lives in `APP_DATA_DIR` and is backed up by Umbrel's Backup tool while installed.

## WebUI & Network Features

- **WebUI Path:** Located at `/webui` with pre-configured CORS headers (`Access-Control-Allow-Origin: *`, `GET`, `POST`, `PUT`, `OPTIONS`).
- **Bootstrap Nodes:** Configured with default multiaddrs plus static IP fallback bootstrap nodes to guarantee swift network connectivity even on networks with restricted DNS.
- **Decommissioned Services:** Defunct `AutoConf` (`conf.ipfs-mainnet.org`) is disabled to prevent timeout errors on startup.
- **Clean Subreaper:** Uses `tini -s` to register as a subreaper and reap zombie processes without warnings.
