# Safety and limits

## Safety model

kubefix runs next to your other clusters and must not touch them:

- It works only with its own kind cluster, `kubefix`, and its own kubeconfig in `~/.kubefix`. It never
  reads or writes `~/.kube/config`, and it ignores an inherited `KUBECONFIG`.
- It records the ID of the container it created. Before it deletes the cluster, the name, the kind label
  and the full container ID must match, and no other container may carry the label. Otherwise it deletes
  nothing. There is no force option.
- It never starts, stops or changes another container, not even to free memory.
- In `KUBEFIX_HOME` it deletes or replaces a file only if the content is what kubefix wrote, and it follows
  no symlink there. Your own files stay, and so does a file of kubefix that you changed. If such a file is
  in the way, kubefix stops with exit code 3 and names it. The one limit: a file that is byte for byte equal
  to one that kubefix writes counts as its own.
- An existing `kubeconfig` there that kubefix did not create stops `start` before a cluster is created.
  Changes that `kubectl config` or `kubens` makes to the kubeconfig of kubefix, such as another default
  namespace, are fine. If it holds other clusters or comments, `reset --all` deletes nothing.
- `reset SCENARIO` removes only what that scenario owns. Cluster-wide objects from before the first start
  are never removed.

Set `KUBEFIX_HOME` to keep the files elsewhere, and `KUBEFIX_CLUSTER_NAME` (`kubefix-` plus lowercase
letters and digits) to use another cluster name.

## Limits

- The platform rules are printed in every scenario, but each scenario checks only the rules that its own
  shortcuts are likely to break. For example, `orders-timeout` does not notice a removed memory limit.
- Some ways around a rule are known and not detected:
  - a container that publishes itself with a `hostPort`;
  - a second ClusterRole with the same rights that is bound to another named account;
  - the Service `edge` of the ingress controller changed to `NodePort`.
- Only a liveness probe with `httpGet` is accepted. An `exec` or `tcpSocket` probe is `unsafe`, even if it
  works.
- How fast a hanging container is restarted is calculated from the probe settings. kubefix does not hang a
  container to measure it.
- kubefix is not tamper-proof. Whoever can read its source can read the answers.
- `reset` does not repair changes elsewhere in the cluster, such as edits in `kube-system`. Use
  `reset --all` then.
