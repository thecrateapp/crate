"""YAML loading for the Compose files, which use Compose's `!override` and `!reset` tags."""

from pathlib import Path

import yaml


class ComposeLoader(yaml.SafeLoader):
    """Safe loader that reads Compose's merge tags as the plain value they wrap."""


def _plain(loader, node):
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    return loader.construct_scalar(node)


ComposeLoader.add_constructor("!override", _plain)
ComposeLoader.add_constructor("!reset", _plain)


def load_compose(source: str | Path):
    """Parse Compose YAML from a path or from text."""
    text = source.read_text() if isinstance(source, Path) else source
    return yaml.load(text, Loader=ComposeLoader)  # noqa: S506 - safe subclass
