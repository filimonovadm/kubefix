# Spoilers

> **Warning: this page contains the cause and the fix of every scenario.** Play first, read later.

The "shortcut" is a tempting change that makes the symptom go away and breaks something else. kubefix
answers it with the verdict `unsafe`.

## catalog-unavailable

- **Topic:** DNS
- **Cause:** the egress NetworkPolicy of `web` allows `catalog:8080` but not port 53, so `web` cannot
  resolve the name `catalog`.
- **Fix:** allow UDP and TCP port 53 to the pods `k8s-app=kube-dns` in `kube-system`.
- **Shortcut:** delete the NetworkPolicy. Then `web` can also reach `billing`.

## orders-timeout

- **Topic:** NetworkPolicy
- **Cause:** the policy on `orders` admits pods labelled `app=frontend`, but the client pods are now
  labelled `app=storefront`.
- **Fix:** admit `app=storefront`. Labelling the client pods `app=frontend` again also works.
- **Shortcut:** admit every pod with `podSelector: {}`.

## flags-missing

- **Topic:** RBAC
- **Cause:** the service runs as ServiceAccount `flags`, but the subject of the RoleBinding is still
  `default`. The API answers 403.
- **Fix:** make `flags` the subject of the RoleBinding.
- **Also accepted:** a second RoleBinding for `flags`. The old one for `default` may stay, because `default`
  had this access before.
- **Shortcut:** bind `flags` to `cluster-admin`. Giving the Role to other accounts or to a group such as
  `system:serviceaccounts` is `unsafe` too.
- **Known gap:** a new ClusterRole with the same rights, bound to another named account, is not noticed.

## search-restarts

- **Topic:** probes
- **Cause:** the app needs 20 seconds to warm up, and the liveness probe kills it after about 9.
- **Fix:** add a `startupProbe`, or give the liveness probe enough time, for example with
  `initialDelaySeconds: 25`.
- **Shortcut:** remove the liveness probe. Then a hanging container stays forever.
- **Bounds:** one attempt of a probe takes `periodSeconds` or `timeoutSeconds`, whichever is longer.
  - In use, a hang must be detected within 60 seconds after the app became ready: attempt x
    `failureThreshold`, plus the part of `initialDelaySeconds` beyond the 20 seconds of warm-up.
  - A start that hangs must end within 300 seconds: `initialDelaySeconds` plus attempt x
    `failureThreshold` of the `startupProbe`. This is the value of the usual example, 30 x 10 seconds, and
    15 times what the app needs.
  - After either, the container gets at most 60 more seconds to stop. This is the
    `terminationGracePeriodSeconds` of the probe, or that of the pod if the probe has none. So a hang in use
    can last up to 120 seconds in all.
  - These are calculated from the settings. kubefix does not hang a container.
- **Only `httpGet` counts:** the liveness probe must use `httpGet` on `/healthz`. kubefix cannot tell from the
  settings whether an `exec`, `tcpSocket` or `grpc` probe would notice a hang, so it answers `unsafe` even
  if yours would. A `startupProbe` may be of any type.
- **Also `unsafe`:** a probe that asks another host (`httpGet.host`) or another port than 8080, or a probe on
  an added container. It says nothing about the search container.

## report-crashes

- **Topic:** OOM
- **Cause:** the service loads a dataset of 100 MiB with a memory limit of 64Mi. The kernel kills it, and
  the container state shows `OOMKilled` with exit code 137.
- **Fix:** raise the limit, for example to 192Mi.
- **Shortcut:** remove the limit. Then one service can use up the memory of the node.

## uploads-down

- **Topic:** PVC
- **Cause:** the PersistentVolumeClaim names the StorageClass `fast-ssd`, which does not exist here.
- **Fix:** recreate the claim with the class `standard`. Creating a class `fast-ssd` for the provisioner
  of the cluster also works.
- **Shortcut:** use an `emptyDir`. Then uploads disappear with the pod.

## site-404

- **Topic:** Ingress
- **Cause:** the Ingress has `ingressClassName: nginx`, left over from a migration. The only class is
  `traefik`.
- **Fix:** set `ingressClassName: traefik`. Creating an IngressClass `nginx` for the controller
  `traefik.io/ingress-controller` also works.
- **Shortcut:** add a catch-all Ingress without a host. Then the shop answers for every host name. A Service
  of type `NodePort` or `LoadBalancer`, or one with `externalIPs`, is `unsafe` too, also as an addition. In
  another namespace it is `unsafe` if its endpoints, written by hand, hold the address of a shop pod.
- **Known gaps:** a `hostPort` on the shop container, and the Service `edge` changed to `NodePort`.

## payments-stuck

- **Topic:** scheduling
- **Cause:** the CPU request is `100` instead of `100m`. No node has 100 CPUs.
- **Fix:** request `100m`. Setting only limits also works, because Kubernetes copies a limit into a request
  that is not set. So does a LimitRange with sufficient defaults. The requests of the running pods count.
- **Shortcut:** remove the resource requests. Then nothing is reserved for payments.

## api-stale

- **Topic:** failed rollout
- **Cause:** version 2.0 reads the key `session-key` of a Secret that holds `session_key`. The new pods
  wait with `CreateContainerConfigError`, and the old ones keep serving.
- **Fix:** refer to the key that exists.
- **Shortcut:** mark the reference `optional: true`. Then 2.0 starts and does not sign sessions.

## shop-deploy-blocked

- **Topic:** Helm release
- **Cause:** an upgrade was killed while its pre-upgrade hook ran, so the last revision is
  `pending-upgrade`, and Helm refuses a new one: "another operation is in progress".
- **Fix:** `helm rollback shop 1`, then run the deploy command. Deleting the Secret of the pending
  revision and then running the deploy command also works.
- **Also accepted:** `helm rollback shop 2` alone. Revision 2 is the interrupted upgrade, so this deploys
  1.1 and the release records are correct. But a rollback runs no pre-upgrade hook, so the migration of
  version 1.1 **is skipped**. kubefix does not check the migration. In production, run the deploy command
  after the rollback.
- **Shortcut:** `kubectl set env deployment/shop VERSION=1.1`. The app is up to date, but the release
  records are not.
- **Not a fix either:** `helm uninstall` and `helm install` lose the release history.
- **After the shortcut:** `helm rollback` fails with a field conflict, because `kubectl` now owns the
  changed field. Running the deploy command after the failed rollback still succeeds.
