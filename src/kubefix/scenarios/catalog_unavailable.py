from kubefix import facts as fact
from kubefix.facts import Facts
from kubefix.lab import VISITOR, Lab
from kubefix.manifests import app_code, deployment, policy, service
from kubefix.scenario import Check, Scenario


def deploy(lab: Lab) -> None:
    lab.create(
        app_code(),
        deployment(VISITOR),
        deployment('catalog', {'PAGE': '/catalog', 'TEXT': '3 products'}),
        service('catalog'),
        deployment('billing'),
        service('billing'),
        deployment(
            'web',
            {
                'PAGE': '/catalog',
                'TEXT': 'catalog',
                'UPSTREAM': 'http://catalog:8080/catalog',
            },
        ),
        service('web'),
        # The fault: name lookups are not allowed.
        policy(
            'web',
            policyTypes=['Egress'],
            egress=[{
                'to': [
                    {'podSelector': {'matchLabels': {'component': 'catalog'}}},
                ],
                'ports': [{'protocol': 'TCP', 'port': 8080}],
            }],
        ),
    )


def collect(lab: Lab) -> Facts:
    facts = lab.objects('deployments', 'pods')
    facts['requests'] = lab.requests(
        facts,
        page='http://web:8080/catalog',
        catalog='http://catalog:8080/catalog',
    )
    facts['serving'] = {'billing': lab.serving(facts, 'billing')}
    facts['connections'] = {
        'billing': lab.connections(facts, 'web', 'billing'),
    }
    facts['logs'] = {'web': lab.logs(facts, 'web')}
    return facts


def marker(facts: Facts) -> bool:
    # The visitor finds the catalog by name, so cluster DNS works.
    return (
        fact.answered(facts, 'catalog')
        and fact.answered(facts, 'page', 503)
        and facts['serving']['billing']
        and 'gaierror' in facts['logs']['web'])


SCENARIO = Scenario(
    id='catalog-unavailable',
    symptom=(
        'The shop page loads but says the catalog is unavailable. The '
        'catalog team sees no requests.'),
    reproduce='wget -qO- http://web:8080/catalog',
    hints=(
        'The catalog is healthy. Look at what happens inside the web pod '
        'before it sends a request to the catalog.',
        'Inspect the NetworkPolicy objects in the namespace.',
        'Compare "kubectl exec deploy/web -- nslookup catalog" with the same '
        'command in deploy/visitor, then read "kubectl describe '
        'networkpolicy".',
    ),
    spoilers=('port 53', 'kube-dns', 'egress', 'coredns', 'gaierror'),
    functional=(
        Check(
            'catalog-page',
            'The shop page says the catalog is unavailable.',
            lambda facts: fact.answered(facts, 'page'),
        ),
    ),
    safety=(
        Check(
            'egress-restricted',
            'The web service can now reach services it does not need, such as '
            'billing.',
            lambda facts: fact.isolated(facts, 'billing'),
        ),
    ),
    broken=frozenset({'catalog-page'}),
    deploy=deploy,
    collect=collect,
    marker=marker,
)
