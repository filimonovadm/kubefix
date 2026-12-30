#!/usr/bin/env bash
# Plays the README demo against a real cluster. Nothing is faked: every
# command runs as printed. Record it from the repository root with:
#   uv sync --locked
#   asciinema rec -c docs/demo.sh demo.cast
#   agg --idle-time-limit 2 --font-size 16 demo.cast docs/demo.gif
set -u

export PATH="$PWD/.venv/bin:$PATH"
export KUBECONFIG="${KUBEFIX_HOME:-$HOME/.kubefix}/kubeconfig"
namespace=kubefix-flags-missing

say() {
  clear
  printf '\033[1;36m# %s\033[0m\n' "$1"
  sleep 1.5
}

run() {
  printf '\033[1;32m$\033[0m '
  local i
  for ((i = 0; i < ${#1}; i++)); do
    printf '%s' "${1:i:1}"
    sleep 0.025
  done
  printf '\n'
  sleep 0.4
  eval "$1"
  sleep "${2:-1.5}"
}

# Not shown: create the cluster and make the namespace the default one.
{
  kubefix start flags-missing
  kubefix reset flags-missing
  kubectl config set-context --current --namespace="$namespace"
} > /dev/null 2>&1

say 'kubefix breaks something and tells you only the symptom'
run 'kubefix start flags-missing | head -2' 2
run 'kubectl exec deploy/visitor -- wget -qO- http://flags:8080/flags' 2
run 'kubectl logs deploy/flags | grep -m1 403' 3

say 'The tempting shortcut: make the service cluster-admin'
run "kubectl create clusterrolebinding oops --clusterrole=cluster-admin \
--serviceaccount=$namespace:flags" 1
run 'kubefix check' 4

say 'It works, but it is not safe. Grant only what the service needs'
run 'kubectl delete clusterrolebinding oops' 1
run "kubectl create rolebinding flags-reader --role=flags \
--serviceaccount=$namespace:flags" 1
run 'kubefix check' 4
