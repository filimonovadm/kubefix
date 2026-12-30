"""The small HTTP service that every kubefix workload runs."""

import os
import signal

# Python as PID 1 ignores SIGTERM unless a handler is installed, and
# then a container that must stop keeps running until it is killed.
signal.signal(signal.SIGTERM, lambda *_: os._exit(0))

import hashlib
import json
import socketserver
import ssl
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path

PORT = 8080
UPSTREAM_TIMEOUT = 3
ACCOUNT = Path('/var/run/secrets/kubernetes.io/serviceaccount')

PAGE = os.environ.get('PAGE', '/')
TEXT = os.environ.get('TEXT', 'ok')
VERSION = os.environ.get('VERSION', '')


def upstream_page(url: str) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=UPSTREAM_TIMEOUT) as reply:
            return 200, f'{TEXT}: {reply.read().decode()}'
    except OSError as error:
        reason = getattr(error, 'reason', error)
        log(f'{url}: {type(reason).__name__}: {reason}')
        if isinstance(reason, TimeoutError):
            return 504, f'{TEXT}: timed out'
        return 503, f'{TEXT}: unavailable'


def config_page(name: str) -> tuple[int, str]:
    namespace = (ACCOUNT / 'namespace').read_text()
    request = urllib.request.Request(
        'https://kubernetes.default.svc/api/v1/namespaces/'
        f'{namespace}/configmaps/{name}',
        headers={'Authorization': f'Bearer {(ACCOUNT / 'token').read_text()}'},
    )
    context = ssl.create_default_context(cafile=str(ACCOUNT / 'ca.crt'))
    try:
        with urllib.request.urlopen(
                request, timeout=UPSTREAM_TIMEOUT, context=context) as reply:
            return 200, json.dumps(json.load(reply)['data'])
    except urllib.error.HTTPError as error:
        log(f'the Kubernetes API answered {error.code}')
    except OSError as error:
        log(f'the Kubernetes API did not answer: {error}')
    return 503, f'{TEXT}: unavailable'


def storage_page(directory: str) -> tuple[int, str]:
    file = Path(directory) / 'last-visit'
    file.write_text(str(time.time()))
    return 200, f'{TEXT}: stored at {file.read_text()}'


def page() -> tuple[int, str]:
    if url := os.environ.get('UPSTREAM'):
        return upstream_page(url)
    if name := os.environ.get('CONFIG_MAP'):
        return config_page(name)
    if directory := os.environ.get('DATA_DIR'):
        return storage_page(directory)
    return 200, TEXT


def session() -> str:
    """Tell which key signs sessions, without showing the key."""
    key = os.environ.get('SESSION_KEY')
    fingerprint = hashlib.sha256(key.encode()).hexdigest() if key else None
    return json.dumps({'version': VERSION, 'key_fingerprint': fingerprint})


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == PAGE:
            self.reply(*page())
        elif self.path in ('/', '/healthz', '/ready'):
            self.reply(200, 'ok')
        elif self.path == '/version':
            self.reply(200, VERSION)
        elif self.path == '/session':
            self.reply(200, session())
        else:
            self.reply(404, 'no such page')

    def reply(self, status: int, text: str) -> None:
        body = (text + '\n').encode()
        self.send_response(status)
        self.send_header('Content-Type', 'text/plain')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, template: str, *values: object) -> None:
        if self.path not in ('/healthz', '/ready'):
            log(template % values)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64


def log(message: str) -> None:
    print(message, flush=True)


def main() -> None:
    if seconds := os.environ.get('TASK_SECONDS'):
        log('migration started')
        time.sleep(float(seconds))
        log('migration finished')
        return
    if seconds := os.environ.get('STARTUP_SECONDS'):
        log('loading the index')
        time.sleep(float(seconds))
    dataset = b''
    if size := os.environ.get('DATASET_MIB'):
        log(f'loading a dataset of {size} MiB')
        dataset = b'x' * (int(size) << 20)
    log(f'listening on port {PORT}, {len(dataset)} bytes loaded')
    with Server(('', PORT), Handler) as server:
        server.serve_forever()


if __name__ == '__main__':
    main()
