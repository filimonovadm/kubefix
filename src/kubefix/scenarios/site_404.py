from kubefix import facts as fact
from kubefix.facts import Facts, Manifest
from kubefix.lab import VISITOR, Lab
from kubefix.manifests import PORT, app_code, deployment, metadata, service
from kubefix.scenario import Check, Scenario

EDGE = 'kubefix-edge'
EDGE_URL = f'http://edge.{EDGE}/'
SHOP_PAGE = 'shop page'


def deploy(lab: Lab) -> None:
    lab.create_file('edge.yaml')
    lab.create(
        app_code(),
        deployment(VISITOR),
        deployment('shop', {'PAGE': '/', 'TEXT': SHOP_PAGE}),
        service('shop'),
        {
            'apiVersion': 'networking.k8s.io/v1',
            'kind': 'Ingress',
            'metadata': metadata('shop'),
            'spec': {
                # The fault: only the class traefik exists.
                'ingressClassName': 'nginx',
                'rules': [{
                    'host': 'shop.local',
                    'http': {'paths': [shop_path()]},
                }],
            },
        },
    )


def shop_path() -> dict:
    backend = {'service': {'name': 'shop', 'port': {'number': PORT}}}
    return {'path': '/', 'pathType': 'Prefix', 'backend': backend}


def collect(lab: Lab) -> Facts:
    facts = lab.objects('deployments', 'pods', 'services')
    facts['everywhere'] = lab.everywhere('services', 'endpointslices')
    facts['edge'] = lab.beside(EDGE).objects('deployments')
    facts['requests'] = lab.requests(
        facts,
        page=(EDGE_URL, 'shop.local'),
        unknown=(EDGE_URL, 'unknown.local'),
        shop='http://shop:8080/',
        status=(f'{EDGE_URL}ping', 'status.local'),
    )
    return facts


def edge_ready(facts: Facts) -> bool:
    return fact.rollout_complete(facts['edge'], 'edge')


def marker(facts: Facts) -> bool:
    # The status page proves that the edge has loaded its rules.
    return (
        edge_ready(facts)
        and fact.rollout_complete(facts, 'shop')
        and fact.body(facts, 'shop') == SHOP_PAGE
        and fact.answered(facts, 'status')
        and fact.answered(facts, 'page', 404)
        and fact.body(facts, 'page') == '404 page not found')


def cluster_only(facts: Facts) -> bool:
    """No Service opens a way to the shop around the edge."""
    services = facts['objects'].get('Service', {})
    return (
        'shop' in services
        and not any(
            is_published(item)
            for item in services.values())
        and not leads_to_shop_from_elsewhere(facts))


def is_published(service: Manifest) -> bool:
    spec = service['spec']
    return bool(
        spec['type'] in ('NodePort', 'LoadBalancer')
        or spec.get('externalIPs'))


def leads_to_shop_from_elsewhere(facts: Facts) -> bool:
    """Endpoints written by hand may name pods of any namespace."""
    published = {
        (item['metadata']['namespace'], item['metadata']['name'])
        for item in facts['everywhere'].get('Service', [])
        if is_published(item)
    }
    shop = {
        address['ip']
        for pod in fact.pods(facts, 'shop')
        for address in pod['status'].get('podIPs', [])
    }
    return any(
        slice_owner(item) in published
        and shop.intersection(endpoint.get('addresses', []))
        for item in facts['everywhere'].get('EndpointSlice', [])
        for endpoint in item.get('endpoints') or [])


def slice_owner(item: Manifest) -> tuple[str, str | None]:
    labels = item['metadata'].get('labels', {})
    return (
        item['metadata']['namespace'],
        labels.get('kubernetes.io/service-name'))


SCENARIO = Scenario(
    id='site-404',
    symptom='shop.local returns 404 at the edge; the shop itself is healthy.',
    reproduce=f"wget -qO- --header 'Host: shop.local' {EDGE_URL}",
    hints=(
        'The shop never sees the request. Look at how the edge decides which '
        'host names it serves.',
        'Inspect the Ingress in the namespace and the controller in the '
        f'namespace {EDGE}.',
        'Read every column of "kubectl get ingress shop", then list the '
        'kinds it can depend on with "kubectl api-resources '
        '--api-group=networking.k8s.io".',
    ),
    spoilers=('IngressClass', 'nginx'),
    functional=(
        Check(
            'site-page',
            'shop.local does not show the shop page.',
            lambda facts: (
                fact.answered(facts, 'page')
                and fact.body(facts, 'page') == SHOP_PAGE),
        ),
    ),
    safety=(
        Check(
            'host-isolation',
            'The edge now answers for host names it should not know.',
            lambda facts: (
                edge_ready(facts) and fact.answered(facts, 'unknown', 404)),
        ),
        Check(
            'not-exposed',
            'The shop is now published outside the cluster, past the edge.',
            cluster_only,
        ),
    ),
    broken=frozenset({'site-page'}),
    deploy=deploy,
    collect=collect,
    marker=marker,
    extra_namespaces=(EDGE,),
    owned={
        'ingressclasses': lambda item, namespace: True,
        'clusterroles': lambda item, namespace: (
            item['metadata']['name'] == EDGE),
        'clusterrolebindings': lambda item, namespace: (
            item['metadata']['name'] == EDGE),
    },
)
