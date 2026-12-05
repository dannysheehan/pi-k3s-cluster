# Traefik HTTPS canary

`tls-canary.yml` manages a dedicated certificate, TLSOption and IngressRoute
for `tls-canary.home.ftmon.org` in the `homepage` namespace. The controller
issues certificates with lego and Cloudflare DNS-01, following the
[Forgejo issuance workflow](https://github.com/dannysheehan/homelab-git-server/blob/main/TLS-RUNBOOK.md).
Traefik serves HTTPS at `192.168.1.200`. The canary requires TLS 1.3 and uses
Go's default key-exchange groups, including X25519MLKEM768.

## Controller setup

Run `uv sync --locked --all-groups` and install the collections from
`requirements.yml`. The controller needs the lego version pinned in
`group_vars/all.yml`, Go 1.25 or newer, kubectl and OpenSSL. The playbook runs
locally without sudo and uses `~/.kube/config-rpi` by default.

Supply `tls_canary_acme_email` and `vault_tls_canary_cloudflare_token` in a
private variable file outside Git. The token needs Cloudflare DNS edit and
zone read access for the hostname's zone. Existing encrypted Forgejo variables
can be reused with explicit variable mappings and that vault's password file.

For the existing Forgejo checkout, load its encrypted vault and map the token.
Replace the example email with your ACME contact address. Do not load Forgejo's
entire `vars.yml` with `-e`: it sets a Synology Python interpreter path, which
overrides this playbook's local Python interpreter. The prompt takes the
Forgejo Ansible Vault password.

```sh
uv run ansible-playbook tls-canary.yml --tags issue,deploy \
  -e @../homelab-git-server/group_vars/all/vault.yml \
  -e tls_canary_acme_email=admin@example.com \
  -e 'vault_tls_canary_cloudflare_token={{ vault_forgejo_tls_cloudflare_token }}' \
  --vault-id forgejo@prompt
```

A dedicated private variable file is also supported.

```sh
uv run ansible-playbook tls-canary.yml --tags issue,deploy \
  -e @/private/path/tls-canary.yml \
  --vault-password-file /private/path/vault-password
```

An optional first issuance with `--tags issue -e tls_canary_staging=true`
uses separate staging state. Deployment requires production certificates.

ACME account state and private keys live under
`~/.local/share/pi-cluster-tls/letsencrypt`. Keep this directory private and
include it in controller backups. The Cloudflare token is written to a temporary
0600 file for lego and removed after the command. Secret contents are suppressed
in Ansible output. The Kubernetes Secret contains the leaf followed by the
issuer chain in `tls.crt` and the matching private key in `tls.key`.

## Verification and renewal

The deploy tag verifies the leaf hostname, system-trusted chain, key match and
at least 21 days of remaining validity before replacing the Secret. It then
waits for the LoadBalancer and every ready Traefik replica to serve that exact
certificate and pass the following checks.

| Check | Required result |
| --- | --- |
| TLS 1.3 with X25519MLKEM768 only | Trusted handshake and HTTP 200 |
| TLS 1.3 with X25519 only | Trusted handshake and HTTP 200 |
| TLS 1.2 with the canary SNI hostname | Explicit protocol-version rejection |
| Ready serving replicas | At least two, each checked through a temporary local port-forward |

```sh
uv run ansible-playbook tls-canary.yml --tags verify
uv run ansible-playbook tls-canary.yml --tags issue,deploy \
  -e @/private/path/tls-canary.yml \
  --vault-password-file /private/path/vault-password
```

Renewal is controller-operated. Run issuance/deployment regularly with the
vault available and monitor the served certificate's expiry. Lego renews when
due. Deployment also retries a previous successful issuance whose Kubernetes
upload failed. Each changed certificate saves the previous Secret to
`~/.local/share/pi-cluster-tls/rollback/tls-canary.home.ftmon.org-secret.json`.
An unchanged rerun preserves that rollback copy.

For a one-time renewal rehearsal, add `-e tls_canary_force_renewal=true` to
`--tags issue,deploy`, then run `--tags verify`. Record the old and new leaf
fingerprints. Repeated forced renewals consume ACME issuance limits.

Verification connects directly to the LoadBalancer using the hostname for
SNI and HTTP Host. It also checks each pod's HTTPS port 8443 independently.
To use the canary in a browser, publish a LAN DNS record for
`tls-canary.home.ftmon.org` pointing to `192.168.1.200`. A direct client check
before DNS publication is available with curl.

```sh
curl --fail --show-error \
  --resolve tls-canary.home.ftmon.org:443:192.168.1.200 \
  https://tls-canary.home.ftmon.org/
```

## Rollback and ownership

Ansible owns this canary's TLSOption, IngressRoute and Secret. Application
routes continue to be managed in the NAS `home-gitops` repository. Promote the
validated policy there for each application after checking its clients and
health checks. Check any mTLS requirements and keep them in the promoted
TLSOption. Gateway HTTPS listeners need their own certificate and policy
validation.

To restore the previous certificate, apply the private backup and verify
against its leaf certificate. Preserve the new ACME files for diagnosis.

```sh
kubectl --kubeconfig ~/.kube/config-rpi apply -f \
  ~/.local/share/pi-cluster-tls/rollback/tls-canary.home.ftmon.org-secret.json
jq -r '.data["tls.crt"]' \
  ~/.local/share/pi-cluster-tls/rollback/tls-canary.home.ftmon.org-secret.json \
  | base64 --decode > /tmp/tls-canary-previous.crt
go run scripts/verify-tls.go \
  -hostname tls-canary.home.ftmon.org \
  -certificate /tmp/tls-canary-previous.crt \
  -kubeconfig ~/.kube/config-rpi
```

To remove the canary, delete its route before the certificate resources.

```sh
kubectl --kubeconfig ~/.kube/config-rpi -n homepage delete ingressroute tls-canary
kubectl --kubeconfig ~/.kube/config-rpi -n homepage delete tlsoption tls-canary
kubectl --kubeconfig ~/.kube/config-rpi -n homepage delete secret tls-canary
```

## Live validation record (2026-12-05)

Production issuance and deployment passed. The LoadBalancer and both ready
Traefik replicas (`traefik-748b5bc945-bg2xs` and `traefik-748b5bc945-pv6vn`)
passed trusted TLS 1.3 with forced X25519MLKEM768 and forced X25519, returned
HTTP 200 with the canary SNI/Host, and explicitly rejected TLS 1.2. All served
the same leaf certificate:

```text
SHA-256: 60f64ee23b2fe5c33228fa9c6c0df384db506ca342d84bd8e85257953e76d3e6
Expires: 2027-03-05T04:33:46Z
```

An independent deployment rerun passed with `changed=0` and repeated all TLS
checks. No previous certificate existed at initial deployment, so the rollback
backup was correctly skipped. A forced renewal then replaced the certificate
successfully, with all TLS checks passing against the new leaf:

```text
SHA-256: bb2ad551e4d4d3dd1e284bb60b9edc284ae85a773eb50ef2424a9d3ff10c785a
Expires: 2027-03-05T04:42:37Z
```

The replacement saved the original certificate and matching private key in the
rollback Secret file with mode 0600. Another deployment passed with `changed=0`
and preserved both the backup contents and modification time. The backup was
validated locally; restoring it to the live cluster was not exercised.

The route inventory contains HTTP application routes for Homepage, Hubble,
Longhorn, Grafana, VictoriaLogs and VictoriaMetrics, the Traefik dashboard on
its internal entry point, and an HTTP-only Gateway on port 8000. The canary is
the only TLSOption and has no client-certificate requirement or TLS 1.2
exception. Application routes remain owned by the NAS `home-gitops` repository.
The validated client is the Go verifier; browser and external health-check
compatibility, application HTTPS promotion, and Gateway HTTPS are not covered
by these results. Validate those clients and any application mTLS requirements
before promotion.

## Local checks

```sh
uv run ansible-playbook --syntax-check tls-canary.yml
uv run yamllint -c .yamllint.yml tls-canary.yml tasks/tls-canary-*.yml
ANSIBLE_CONFIG=ansible.ci.cfg uv run ansible-lint tls-canary.yml
go test scripts/verify-tls.go scripts/verify-tls_test.go
```

The Go regression test uses a temporary trusted certificate and local TLS
servers to check hybrid/classical success, rejection of TLS 1.2 acceptance,
fingerprint mismatch and hostname mismatch.
