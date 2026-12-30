"""Search for words that would spoil a scenario."""

from collections.abc import Iterable

TOPIC_WORDS = (
    'dns',
    'networkpolicy',
    'network policy',
    'rbac',
    'probe',
    'oom',
    'pvc',
    'persistentvolumeclaim',
    'ingress',
    'schedul',
    'rollout',
    'helm',
)


def words_in(text: str, words: Iterable[str]) -> list[str]:
    folded = text.casefold()
    return [
        word
        for word in words
        if word.casefold() in folded
    ]
