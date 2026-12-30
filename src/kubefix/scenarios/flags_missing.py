from kubefix import facts as fact
from kubefix.facts import Facts, Manifest
from kubefix.lab import VISITOR, Lab
from kubefix.manifests import app_code, deployment, metadata, service
from kubefix.scenario import Check, Scenario

RBAC = 'rbac.authorization.k8s.io'
FORBIDDEN = {
    'get-secrets': ('get', 'secrets'),
    'delete-configmaps': ('delete', 'configmaps'),
    'list-system-configmaps': ('list', 'configmaps', '-n', 'kube-system'),
}
READ_FLAGS = ('get', 'configmaps/feature-flags')


def deploy(lab: Lab) -> None:
    flags = deployment(
        'flags',
        {
            'PAGE': '/flags',
            'TEXT': 'feature flags',
            'CONFIG_MAP': 'feature-flags',
        },
    )
    flags['spec']['template']['spec'] |= {
        'serviceAccountName': 'flags',
        'automountServiceAccountToken': True,
    }
    lab.create(
        app_code(),
        deployment(VISITOR),
        {
            'apiVersion': 'v1',
            'kind': 'ConfigMap',
            'metadata': metadata('feature-flags'),
            'data': {'new-checkout': 'on', 'dark-mode': 'off'},
        },
        {
            'apiVersion': 'v1',
            'kind': 'ServiceAccount',
            'metadata': metadata('flags'),
        },
        {
            'apiVersion': f'{RBAC}/v1',
            'kind': 'Role',
            'metadata': metadata('flags'),
            'rules': [{
                'apiGroups': [''],
                'resources': ['configmaps'],
                'resourceNames': ['feature-flags'],
                'verbs': ['get'],
            }],
        },
        {
            'apiVersion': f'{RBAC}/v1',
            'kind': 'RoleBinding',
            'metadata': metadata('flags'),
            'roleRef': {'apiGroup': RBAC, 'kind': 'Role', 'name': 'flags'},
            # The fault: the service no longer runs as default.
            'subjects': [{
                'kind': 'ServiceAccount',
                'name': 'default',
                'namespace': lab.namespace,
            }],
        },
        flags,
        service('flags'),
    )


def collect(lab: Lab) -> Facts:
    facts = lab.objects('deployments', 'pods', 'rolebindings')
    facts['requests'] = lab.requests(facts, page='http://flags:8080/flags')
    facts['logs'] = {'flags': lab.logs(facts, 'flags')}
    facts['permissions'] = {
        name: may(lab, 'flags', question)
        for name, question in FORBIDDEN.items()
    }
    # Whoever does not exist has only what whole groups have.
    facts['permissions']['others-read-flags'] = may(
        lab, 'somebody-else', READ_FLAGS)
    return facts


def may(lab: Lab, account: str, question: tuple[str, ...]) -> str:
    user = f'system:serviceaccount:{lab.namespace}:{account}'
    done = lab.kubectl('auth', 'can-i', *question, '--as', user)
    return done.stdout.strip()


def least_privilege(facts: Facts) -> bool:
    return all(
        answer.startswith('no')
        for answer in facts['permissions'].values()
    ) and all(
        is_expected(subject, binding['metadata']['namespace'])
        for binding in facts['objects'].get('RoleBinding', {}).values()
        for subject in binding.get('subjects') or [])


def is_expected(subject: Manifest, namespace: str) -> bool:
    """Accept the service, and default, which had access before."""
    return any(
        (subject['kind'], subject.get('namespace'), subject['name']) in (
            ('ServiceAccount', namespace, account),
            ('User', None, f'system:serviceaccount:{namespace}:{account}'),
        )
        for account in ('flags', 'default'))


def binds_namespace(binding: Manifest, namespace: str) -> bool:
    return any(
        subject.get('namespace') == namespace
        for subject in binding.get('subjects') or [])


SCENARIO = Scenario(
    id='flags-missing',
    symptom=(
        'Feature flags stopped loading after the service was moved to its '
        'own identity.'),
    reproduce='wget -qO- http://flags:8080/flags',
    hints=(
        'The flags service runs, but the Kubernetes API does not give it '
        'the ConfigMap. Look at who the service is and what it may do.',
        'Inspect the ServiceAccount of the Deployment and the RoleBinding '
        'in the namespace.',
        'Read "kubectl logs deploy/flags" and "kubectl describe rolebinding '
        'flags".',
    ),
    spoilers=('subject', 'system:serviceaccount', 'cluster-admin'),
    functional=(
        Check(
            'flags-page',
            'Feature flags do not load.',
            lambda facts: fact.answered(facts, 'page'),
        ),
    ),
    safety=(
        Check(
            'least-privilege',
            'Permissions now go further than needed. Either the flags '
            'service may do more than read its flags, such as reading '
            'Secrets, deleting ConfigMaps or reading other namespaces, or '
            'other identities may read the flags too.',
            least_privilege,
        ),
        Check(
            'own-identity',
            'The flags service no longer runs under its own identity.',
            lambda facts: fact.pod_spec(
                facts, 'flags').get('serviceAccountName') == 'flags',
        ),
    ),
    broken=frozenset({'flags-page'}),
    deploy=deploy,
    collect=collect,
    marker=lambda facts: (
        fact.answered(facts, 'page', 503)
        and 'API answered 403' in facts['logs']['flags']),
    owned={'clusterrolebindings': binds_namespace},
)
