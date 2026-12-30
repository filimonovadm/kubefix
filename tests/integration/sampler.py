"""Samples memory and CPU of all running containers during the suite."""

import json
import re
import subprocess
import threading
from collections import defaultdict
from typing import Any

UNITS = {'B': 1, 'KiB': 2**10, 'MiB': 2**20, 'GiB': 2**30}
SIZE = re.compile(r'([0-9.]+)([KMG]iB|B)')


class Sampler:
    def __init__(self, node: str) -> None:
        self._node = node
        self._samples: dict[str, list[tuple[float, float]]] = defaultdict(list)
        self._rounds = 0
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stopped.set()
        self._thread.join()

    def _run(self) -> None:
        while not self._stopped.wait(3):
            done = subprocess.run(
                ['docker', 'stats', '--no-stream', '--format', 'json'],
                capture_output=True,
                text=True,
            )
            if done.returncode:
                continue
            self._rounds += 1
            for line in done.stdout.splitlines():
                item = json.loads(line)
                size = SIZE.match(item['MemUsage'])
                if size:
                    self._samples[item['Name']].append((
                        float(item['CPUPerc'].rstrip('%')) / 100,
                        float(size[1]) * UNITS[size[2]],
                    ))

    def summary(self) -> dict[str, Any]:
        """Averages count a container as idle while it did not run."""
        rounds = max(self._rounds, 1)
        containers = {
            name: {
                'average_cpus': round(
                    sum(v[0] for v in values) / rounds, 2),
                'peak_memory_mib': round(
                    max(v[1] for v in values) / 2**20),
            }
            for name, values in self._samples.items()
        }
        node = containers.pop(self._node, None)
        return {
            'samples': self._rounds,
            'node': node,
            'other_containers': containers,
            'other_average_cpus': round(
                sum(c['average_cpus'] for c in containers.values()), 2),
        }
