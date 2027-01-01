# pi-cluster

Ansible playbooks for a clean-slate, highly available K3s baseline on five
Ubuntu 26.04 ARM64 Raspberry Pi nodes. This repository does not provide a
migration procedure and assumes a fresh deployment with no retained cluster
data.

## Topology

| Function | Name(s) | Address |
|---|---|---|
| API endpoint | kube-vip | `192.168.1.40` |
| Schedulable K3s servers | `pi-ctl-01`, `pi-ctl-02`, `pi-ctl-03` | `.41`, `.42`, `.43` |
| K3s agents | `pi-wrk-01`, `pi-wrk-02` | `.44`, `.45` |

All nodes boot directly from USB SSD root. K3s retains its default data
directory, `/var/lib/rancher/k3s`.

Before bootstrap, follow `docs/RPI-EEPROM.md` to update and inspect the Pi
bootloader, set SD-first recovery followed by USB boot, and prove SSD-root cold boots
with the SD card removed.

## Bootstrap

The controller tooling requires Python 3.13 or newer for Ansible Core 2.22.
`.python-version` selects the controller Python version for local development
and CI. `uv sync` downloads it when needed and updates the project environment.

```bash
uv sync --locked --all-groups
uv run ansible-galaxy collection install --no-deps -r requirements.yml -p ./collections
export KUBECONFIG=~/.kube/config-rpi

uv run ansible-playbook 01-infra-prep.yml
uv run ansible-playbook 02-k3s-install.yml
uv run ansible-playbook k3s-add-master.yml --limit pi-ctl-02 --forks=1
uv run ansible-playbook k3s-add-master.yml --limit pi-ctl-03 --forks=1
uv run ansible-playbook 03-addons.yml
uv run ansible-playbook 04-monitoring.yml
uv run ansible-playbook 05-secrets.yml
uv run ansible-playbook 06-flux.yml
./scripts/verify-cluster.sh
```

K3s nodes remain `NotReady` until Cilium is installed, which is expected. Versions are frozen
in `group_vars/all.yml` and should be changed there first.

Do not rerun `02-k3s-install.yml` against a live cluster. For day-2 changes,
use the dedicated membership playbooks with `--limit`; add K3s servers one at
a time.

## Storage and observability

Longhorn is the default block-storage provider. It stores data in
`/var/lib/longhorn`, uses two replicas, and is restricted to `pi-ctl-03`,
`pi-wrk-01`, and `pi-wrk-02`. Its secondary `storage-network` is intentionally
bridge CNI via `br-storage`; do not change it to ipvlan.

Grafana uses the vaulted `grafana-admin` Secret. VictoriaMetrics ingestion and
queries use the stable `vmsingle-stable` service.

External Secrets Operator integrates the cluster with a dedicated 1Password
vault after baseline bootstrap. Its service-account token is entered privately
and stays out of Git; see `docs/SECRETS.md`.

Synology DS923+ NFS CSI is deliberately deferred until the baseline is proven.
It will be introduced as a non-default RWX StorageClass alongside Longhorn;
the server, export, and credentials remain TBD.

## GitOps

The canonical `home-gitops` remote is the off-cluster Forgejo repository on the
Synology DS923+ at `nas.home.ftmon.org`. Maintainers push over SSH port 2222;
Flux reads the public repository over HTTP port 3000. An in-cluster Git service
is not canonical. Add trusted HTTPS and a tested off-NAS mirror as follow-up
hardening; see `docs/GITOPS.md`.

## Reviewing release updates

Check the [Dependency Dashboard](https://github.com/dannysheehan/pi-k3s-cluster/issues/44)
weekly. Renovate waits for approval before proposing changes that require
companion files. Approve a proposal when you can complete the same PR.

- Verify the release assets and refresh the Gateway API, Multus or Whereabouts
  manifest checksums in `group_vars/all.yml`. Keep networking image tags and
  digests aligned. For Multus also review the versioned thick patch and its
  reference in `03-addons.yml`.
- For actionlint, verify the Linux amd64 archive and update its SHA-256 in
  `.github/workflows/lint.yml`. Keep the attestation check.
- Regenerate Flux manifests and update the bootstrap checksums together.

Digest-only image refreshes follow the usual review flow. Dashboard approval
opens the way for a PR. Review the completed diff and wait for CI before merging.

## Documentation

- `docs/DEPLOYMENT-CHECKLIST.md` — clean-slate deployment gates
- `docs/RPI-EEPROM.md` — SD-recovery-first EEPROM and SSD-root boot preflight
- `docs/SYNOLOGY.md` — off-cluster Git and future non-default NFS storage
- `docs/SECRETS.md` — External Secrets Operator and 1Password bootstrap
- [docs/TLS-CANARY.md](docs/TLS-CANARY.md) — trusted HTTPS, TLS 1.3 and hybrid key-exchange verification
- `docs/AI-WORKGROUPS.md` — model routing and empirical delegation results
- `docs/OPERATIONS.md` — normal operations and component dependencies
- `docs/TROUBLESHOOTING.md` and `docs/RUNBOOKS.md` — diagnosis and recovery
- `docs/UPGRADING.md` and `docs/MAINTENANCE.md` — controlled lifecycle work

## AI-assisted development

The maintainer has used AI tools to help develop this project and update
its documentation. The maintainer decides which changes to merge and
remains responsible for the project.
