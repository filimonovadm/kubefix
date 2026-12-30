#!/usr/bin/env bash
# Install pinned kind, kubectl and helm for linux/amd64 and verify them.
set -euo pipefail

target="${1:?usage: install-tools.sh DIRECTORY}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

fetch() {
  curl -fsSL -o "$work/$2" "$1"
  echo "$3  $work/$2" | sha256sum --check --quiet
}

fetch https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64 \
  kind aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
fetch https://dl.k8s.io/release/v1.36.1/bin/linux/amd64/kubectl \
  kubectl 629d3f410e09bf49b64ae7079f7f0bda1191efed311f7d37fdbab0ad5b0ec2b7
fetch https://get.helm.sh/helm-v4.3.0-linux-amd64.tar.gz \
  helm.tar.gz 86584a54def73570558f66f5111cc53dfed56689637ae32c1201205d494f54fb
tar -xzf "$work/helm.tar.gz" -C "$work" linux-amd64/helm

mkdir -p "$target"
install -m 0755 "$work/kind" "$work/kubectl" "$work/linux-amd64/helm" "$target"
