"""KUBEFIX_HOME may point to a folder with files of the user."""

import json
import os
from pathlib import Path

import pytest

from kubefix import engine
from kubefix.cluster import delete_cluster, ensure_cluster, require_cluster
from kubefix.errors import EnvironmentProblem, ForeignFiles
from kubefix.files import MARKER, copy_folder, remove_copy
from kubefix.lab import Lab
from kubefix.manifests import HERE
from kubefix.report import load_results
from tests.unit.fake import make_tools

ORDERS = 'orders-timeout'
CHART = HERE / 'charts' / 'shop'
FILES = {
    'charts/mine/Chart.yaml': 'name: mine',
    'charts/shop/values.yaml': 'my: values',
    'charts/notes.txt': 'notes',
    'active/mine.json': '{"mine": true}',
    'active/list.json': '[1]',
    'active/text.json': 'not JSON',
    f'active/{ORDERS}.txt': 'notes',
    'locks/cluster': 'my lock',
    'last-error.txt': 'my error\n',
}


def add_files(home: Path) -> None:
    for name, text in FILES.items():
        path = home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    (home / 'charts' / 'empty').mkdir()


def assert_untouched(home: Path) -> None:
    assert (home / 'charts' / 'empty').is_dir()
    for name, text in FILES.items():
        assert (home / name).read_text() == text


@pytest.mark.parametrize('record', ['none', 'cluster', 'cluster is gone'])
def test_foreign_files_survive(record, tools, host, staged):
    staged(ORDERS, 'broken')
    home = tools.settings.home
    if record != 'none':
        ensure_cluster(tools)
    if record == 'cluster is gone':
        host.containers = []
    add_files(home)
    engine.start(tools, ORDERS, 'human')
    assert_untouched(home)
    assert engine.reset_all(tools)
    assert_untouched(home)
    assert not engine.reset_all(tools)
    assert_untouched(home)
    assert not (home / 'active' / f'{ORDERS}.json').exists()


def test_empty_foreign_folders_survive(tools):
    home = tools.settings.home
    for name in ('charts', 'active'):
        (home / name).mkdir(parents=True)
    ensure_cluster(tools)
    delete_cluster(tools)
    assert (home / 'charts').is_dir()
    assert (home / 'active').is_dir()


def test_a_foreign_run_file_is_not_replaced(tools, staged):
    staged(ORDERS, 'broken')
    path = engine.active_file(tools, ORDERS)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'mine': True}))
    with pytest.raises(ForeignFiles, match='not written by kubefix'):
        engine.start(tools, ORDERS, 'human')
    engine.reset_all(tools)
    assert json.loads(path.read_text()) == {'mine': True}


@pytest.mark.parametrize(
    'text', ['{}', '[]', 'null', 'true', '{"name": "kubefix"}'])
def test_a_foreign_cluster_file_is_not_replaced(text, tools, host):
    path = tools.settings.cluster_file
    path.parent.mkdir(parents=True)
    path.write_text(text)
    for command in (ensure_cluster, delete_cluster):
        with pytest.raises(ForeignFiles, match='not written by kubefix'):
            command(tools)
    assert path.read_text() == text
    assert host.called('kind') == []


def test_a_foreign_chart_is_not_replaced(tools, host, staged):
    staged(
        'shop-deploy-blocked',
        'broken',
        deploy=lambda lab: lab.install_chart('shop'),
    )
    add_files(tools.settings.home)
    with pytest.raises(ForeignFiles, match='did not create') as error:
        engine.start(tools, 'shop-deploy-blocked', 'human')
    assert error.value.exit_code == 3
    assert 'kubefix-shop-deploy-blocked' not in host.objects['namespaces']
    assert_untouched(tools.settings.home)


def test_the_error_details_keep_a_foreign_file(tools, staged, short_limit):
    staged(ORDERS, 'fixed')
    add_files(tools.settings.home)
    with pytest.raises(engine.EnvironmentProblem, match='not observed'):
        engine.start(tools, ORDERS, 'human')
    text = (tools.settings.home / 'last-error.txt').read_text()
    assert text.startswith('my error\n')
    assert len(text.splitlines()) == 2


def test_the_chart_is_replaced_and_removed(tools):
    ensure_cluster(tools)
    lab = Lab(tools, 'kubefix-shop-deploy-blocked')
    target = lab.install_chart('shop')
    assert lab.install_chart('shop') == target
    assert Path(target / MARKER).exists()
    copied = target / 'values.yaml'
    assert copied.read_text() == (CHART / 'values.yaml').read_text()
    assert (target / 'templates' / 'shop.yaml').exists()
    delete_cluster(tools)
    assert not target.exists()


def test_files_added_to_the_chart_survive(tmp_path):
    target = tmp_path / 'shop'
    copy_folder(tmp_path, CHART, target)
    mine = target / 'templates' / 'mine.yaml'
    mine.write_text('mine')
    with pytest.raises(ForeignFiles):
        copy_folder(tmp_path, CHART, target)
    remove_copy(tmp_path, CHART, target)
    left = [
        path
        for path in target.rglob('*')
        if path.is_file()
    ]
    assert left == [mine]


def test_a_killed_removal_can_be_repeated(tmp_path):
    target = tmp_path / 'shop'
    copy_folder(tmp_path, CHART, target)
    (target / 'values.yaml').unlink()
    assert (target / MARKER).exists()
    remove_copy(tmp_path, CHART, target)
    assert not target.exists()


# Content that kubefix did not write


def test_a_changed_chart_file_is_kept(tools):
    ensure_cluster(tools)
    lab = Lab(tools, 'kubefix-shop-deploy-blocked')
    changed = lab.install_chart('shop') / 'values.yaml'
    changed.write_text('changed: true')
    with pytest.raises(ForeignFiles, match='did not create'):
        lab.install_chart('shop')
    delete_cluster(tools)
    assert changed.read_text() == 'changed: true'


@pytest.mark.parametrize(
    'change',
    [
        lambda run: None,
        lambda run: [run],
        lambda run: run | {'note': 'mine'},
        lambda run: run | {'attempts': '0'},
        lambda run: run | {'scenario': 'api-stale'},
        lambda run: {
            name: run[name]
            for name in ('scenario', 'run_id')
        },
    ],
)
def test_a_changed_run_file_is_kept(change, tools, staged):
    staged(ORDERS, 'broken')
    engine.start(tools, ORDERS, 'human')
    path = engine.active_file(tools, ORDERS)
    text = json.dumps(change(json.loads(path.read_text())), indent=2) + '\n'
    path.write_text(text)
    for command in (
        lambda: engine.start(tools, ORDERS, 'human'),
        lambda: engine.check(tools, ORDERS, 0),
        lambda: engine.unlock_hint(tools, ORDERS),
        lambda: engine.reset(tools, ORDERS),
    ):
        with pytest.raises(ForeignFiles, match='not written by kubefix'):
            command()
    engine.reset_all(tools)
    assert path.read_text() == text


def test_a_reformatted_run_file_is_kept(tools, staged):
    staged(ORDERS, 'broken')
    engine.start(tools, ORDERS, 'human')
    path = engine.active_file(tools, ORDERS)
    text = json.dumps(json.loads(path.read_text()))
    path.write_text(text)
    engine.reset_all(tools)
    assert path.read_text() == text


@pytest.mark.parametrize(
    'change',
    [
        lambda record: record | {'note': 'mine'},
        lambda record: record | {'baseline': None},
        lambda record: record | {'container_id': 'short'},
        lambda record: {'name': record['name'], 'ready': True},
    ],
)
def test_a_changed_cluster_file_is_kept(change, tools, host):
    ensure_cluster(tools)
    path = tools.settings.cluster_file
    text = json.dumps(change(json.loads(path.read_text())), indent=2) + '\n'
    path.write_text(text)
    for command in (ensure_cluster, require_cluster, delete_cluster):
        with pytest.raises(ForeignFiles, match='not written by kubefix'):
            command(tools)
    assert path.read_text() == text
    assert len(host.called('kind')) == 1


def test_a_changed_result_is_kept(tools, staged):
    staged(ORDERS, 'broken')
    engine.start(tools, ORDERS, 'human')
    run_id = engine.check(tools, ORDERS, 0)['run_id']
    path = tools.settings.results / f'{run_id}.json'
    path.write_text('my notes')
    with pytest.raises(EnvironmentProblem, match=run_id):
        engine.check(tools, ORDERS, 0)
    assert path.read_text() == 'my notes'
    assert engine.active_run(tools, ORDERS).attempts == 1


@pytest.mark.parametrize('moment', ['yesterday', '2026-12-28T10:00:00'])
@pytest.mark.parametrize('folder', ['active', 'results'])
def test_a_record_with_a_damaged_time_is_kept(folder, moment, tools, staged):
    staged(ORDERS, 'broken')
    engine.start(tools, ORDERS, 'human')
    engine.check(tools, ORDERS, 0)
    path = next((tools.settings.home / folder).glob('*.json'))
    data = json.loads(path.read_text()) | {'started_at': moment}
    text = json.dumps(data, indent=2) + '\n'
    path.write_text(text)
    with pytest.raises(ForeignFiles, match='not written by kubefix'):
        engine.check(tools, ORDERS, 0)
    assert path.read_text() == text


# Symlinks


def outside(tmp_path: Path) -> Path:
    folder = tmp_path / 'outside'
    folder.mkdir()
    for path in CHART.rglob('*.yaml'):
        (folder / path.name).write_bytes(path.read_bytes())
    return folder


def contents(folder: Path) -> dict[str, bytes]:
    return {
        path.name: path.read_bytes()
        for path in folder.iterdir()
    }


def test_a_linked_folder_in_the_chart_is_not_followed(tmp_path, tools):
    """Even files that equal the packaged ones are safe outside."""
    ensure_cluster(tools)
    lab = Lab(tools, 'kubefix-shop-deploy-blocked')
    templates = lab.install_chart('shop') / 'templates'
    for path in templates.iterdir():
        path.unlink()
    templates.rmdir()
    folder = outside(tmp_path)
    before = contents(folder)
    templates.symlink_to(folder)
    with pytest.raises(ForeignFiles):
        lab.install_chart('shop')
    delete_cluster(tools)
    assert contents(folder) == before
    assert templates.is_symlink()


@pytest.mark.parametrize(
    'name',
    [
        'active',
        'charts',
        'charts/shop',
        'locks',
        'results',
        'cache',
        'cache/kubectl',
        'cache/helm/repository',
        'helm/data',
    ],
)
def test_a_linked_folder_is_refused(name, tmp_path, tools, host):
    folder = outside(tmp_path)
    before = contents(folder)
    link = tools.settings.home / name
    link.parent.mkdir(parents=True)
    link.symlink_to(folder)
    for command in (ensure_cluster, delete_cluster, require_cluster):
        with pytest.raises(ForeignFiles, match=str(link)):
            command(tools)
    assert contents(folder) == before
    assert link.is_symlink()
    assert host.calls == []


@pytest.mark.parametrize(
    'name',
    [
        'cluster.json',
        'kubeconfig',
        'last-error.txt',
        'locks/cluster',
        f'locks/{ORDERS}',
        f'active/{ORDERS}.json',
    ],
)
def test_a_linked_file_is_refused(name, tmp_path, tools, host, staged):
    staged(ORDERS, 'broken')
    target = tmp_path / 'mine'
    target.write_text('mine')
    link = tools.settings.home / name
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    with pytest.raises(ForeignFiles, match=str(link)):
        engine.start(tools, ORDERS, 'human')
    assert target.read_text() == 'mine'
    assert link.is_symlink()
    assert host.called('kind') == []


def test_a_hard_linked_error_file_is_not_changed(
        tmp_path, tools, staged, short_limit):
    staged(ORDERS, 'fixed')
    target = tmp_path / 'mine'
    target.write_text('mine')
    tools.settings.home.mkdir()
    os.link(target, tools.settings.last_error)
    with pytest.raises(ForeignFiles, match='hard link'):
        engine.start(tools, ORDERS, 'human')
    assert target.read_text() == 'mine'


def test_the_home_itself_may_be_a_link(tmp_path, host, staged):
    staged(ORDERS, 'broken')
    (tmp_path / 'real').mkdir()
    (tmp_path / 'link').symlink_to(tmp_path / 'real')
    tools = make_tools(tmp_path / 'link', host)
    engine.start(tools, ORDERS, 'human')
    assert engine.reset_all(tools)


# The kubeconfig


@pytest.mark.parametrize(
    'text', ['# mine\napiVersion: v1\nkind: Config\n', 'not: [YAML', ''])
@pytest.mark.parametrize('name', ['kubeconfig', 'kubeconfig.lock'])
def test_a_foreign_kubeconfig_is_kept(name, text, tools, host):
    path = tools.settings.home / name
    path.parent.mkdir()
    path.write_text(text)
    with pytest.raises(ForeignFiles, match='No cluster was created'):
        ensure_cluster(tools)
    assert not delete_cluster(tools)
    assert path.read_text() == text
    assert host.called('kind') == []


def test_a_foreign_kubeconfig_is_kept_after_the_start(tools, host):
    ensure_cluster(tools)
    path = tools.settings.kubeconfig
    path.write_text('# mine\n')
    host.config_view = ('kind: Config\n', {})
    with pytest.raises(ForeignFiles, match='cluster was not deleted'):
        delete_cluster(tools)
    assert path.read_text() == '# mine\n'
    assert host.containers
    path.unlink()
    assert delete_cluster(tools)


@pytest.mark.parametrize(
    ('clusters', 'deleted'),
    [(['kind-kubefix'], True), (['kind-kubefix', 'work'], False)],
)
def test_a_kubeconfig_changed_by_kubectl(clusters, deleted, tools, host):
    """Setting the namespace of the context must not block a reset."""
    ensure_cluster(tools)
    path = tools.settings.kubeconfig
    path.write_text('changed by kubectl\n')
    entries = [{'name': c, 'context': {'cluster': c}} for c in clusters]
    host.config_view = (
        'changed by kubectl\n', {'clusters': entries, 'contexts': entries})
    if deleted:
        assert delete_cluster(tools)
        assert not path.exists()
    else:
        with pytest.raises(ForeignFiles):
            delete_cluster(tools)
        assert path.exists()


VIEW = '''contexts:
- context:
    cluster: kind-kubefix
  name: kind-kubefix
kind: Config
'''
INDENTED = '''kind: Config
preferences: {}
contexts:
    - context:
        cluster: kind-kubefix
      name: kind-kubefix
'''


@pytest.mark.parametrize(
    ('text', 'deleted'),
    [
        (INDENTED, True),
        (f'# mine\n{INDENTED}', False),
        (f'{INDENTED}notes: mine\n', False),
    ],
)
def test_a_kubeconfig_indented_by_kubens(text, deleted, tools, host):
    ensure_cluster(tools)
    path = tools.settings.kubeconfig
    path.write_text(text)
    entry = {'name': 'kind-kubefix', 'context': {'cluster': 'kind-kubefix'}}
    host.config_view = (VIEW, {'contexts': [entry]})
    if deleted:
        assert delete_cluster(tools)
        assert not path.exists()
    else:
        with pytest.raises(ForeignFiles, match='comments'):
            delete_cluster(tools)
        assert path.read_text() == text


def test_the_kubeconfig_of_a_lost_cluster_is_replaced(tools, host):
    ensure_cluster(tools)
    host.containers = []
    ensure_cluster(tools)
    host.containers = []
    assert not delete_cluster(tools)
    assert not tools.settings.kubeconfig.exists()


# Paths of the wrong type


@pytest.mark.parametrize(
    ('name', 'kind'),
    [
        ('active', 'file'),
        ('results', 'file'),
        ('charts', 'file'),
        ('charts/shop', 'file'),
        ('locks', 'file'),
        ('cache', 'file'),
        ('cache/helm', 'file'),
        ('helm', 'file'),
        ('cluster.json', 'folder'),
        ('kubeconfig', 'folder'),
        ('last-error.txt', 'folder'),
        ('locks/cluster', 'folder'),
        (f'locks/{ORDERS}', 'folder'),
        (f'active/{ORDERS}.json', 'folder'),
    ],
)
def test_a_wrong_type_is_named(name, kind, tools, host, staged):
    staged(ORDERS, 'broken')
    path = tools.settings.home / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if kind == 'folder':
        path.mkdir()
    else:
        path.write_text('mine')
    with pytest.raises(EnvironmentProblem, match=str(path)):
        engine.start(tools, ORDERS, 'human')
    assert host.called('kind') == []
    assert path.is_dir() if kind == 'folder' else path.read_text() == 'mine'


def test_the_home_is_a_file(tmp_path, host):
    (tmp_path / 'home').write_text('mine')
    tools = make_tools(tmp_path / 'home', host)
    for command in (ensure_cluster, delete_cluster, require_cluster):
        with pytest.raises(EnvironmentProblem, match='not a folder'):
            command(tools)


def test_a_result_that_is_a_folder_is_skipped(tmp_path):
    (tmp_path / 'folder.json').mkdir()
    assert load_results(tmp_path) == ([], 1)
