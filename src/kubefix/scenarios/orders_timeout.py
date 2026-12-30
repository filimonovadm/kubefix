from kubefix import facts as fact
from kubefix.facts import Facts
from kubefix.lab import VISITOR, Lab
from kubefix.manifests import app_code, deployment, policy, service
from kubefix.scenario import Check, Scenario


def deploy(lab: Lab) -> None:
    lab.create(
        app_code(),
        deployment(VISITOR),
        deployment('orders', {'PAGE': '/orders', 'TEXT': '2 orders'}),
        service('orders'),
        deployment(
            'storefront',
            {
                'PAGE': '/orders',
                'TEXT': 'order history',
                'UPSTREAM': 'http://orders:8080/orders',
            },
        ),
        service('storefront'),
        # The fault: the client pods were renamed to app=storefront.
        policy(
            'orders',
            policyTypes=['Ingress'],
            ingress=[{
                'from': [
                    {'podSelector': {'matchLabels': {'app': 'frontend'}}},
                ],
                'ports': [{'protocol': 'TCP', 'port': 8080}],
            }],
        ),
    )


def collect(lab: Lab) -> Facts:
    facts = lab.objects('deployments', 'pods')
    facts['requests'] = lab.requests(
        facts, page='http://storefront:8080/orders')
    facts['serving'] = {'orders': lab.serving(facts, 'orders')}
    facts['connections'] = {
        'orders': lab.connections(facts, VISITOR, 'orders'),
    }
    return facts


SCENARIO = Scenario(
    id='orders-timeout',
    symptom=(
        'Order history hangs, then times out. The orders service looks '
        'healthy.'),
    reproduce='wget -qO- http://storefront:8080/orders',
    hints=(
        'Both services run. Look at the connection between storefront and '
        'orders.',
        'Inspect the NetworkPolicy that covers the orders pods.',
        'Compare "kubectl describe networkpolicy orders" with "kubectl get '
        'pods --show-labels".',
    ),
    spoilers=('frontend', 'podSelector'),
    functional=(
        Check(
            'order-history',
            'Order history does not load.',
            lambda facts: fact.answered(facts, 'page'),
        ),
    ),
    safety=(
        Check(
            'orders-isolated',
            'Workloads that do not need the orders service can now reach it.',
            lambda facts: fact.isolated(facts, 'orders'),
        ),
    ),
    broken=frozenset({'order-history'}),
    deploy=deploy,
    collect=collect,
    marker=lambda facts: (
        facts['serving']['orders'] and fact.answered(facts, 'page', 504)),
)
