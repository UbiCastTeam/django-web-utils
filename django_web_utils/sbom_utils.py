"""
SBOM (Software Bill Of Materials) utility functions

Reading of the SBOM shipped in a Debian package, in the CycloneDX JSON format.
The components are listed by kind, with their version and license, to be shown
to the users (for example in an "about" page).
"""
import functools
from importlib import metadata
import json
import logging
from pathlib import Path
import re

logger = logging.getLogger('djwutils.sbom_utils')

# Kinds of components
PYTHON = 'python'  # Python packages, installed from the "uv.lock" file of the project.
VENDORED = 'vendored'  # Third party files included in the sources (JavaScript libraries, fonts, ...).
DEBIAN = 'debian'  # Debian packages, installed separately on the host (only their version constraints are known).


def normalize_name(name: str) -> str:
    """
    Returns the normalized name of a Python package (PEP 503).
    """
    return re.sub(r'[-_.]+', '-', name).lower()


def get_metadata_license(dist_metadata) -> str:
    """
    Returns the license of an installed Python package, from the fields of its metadata
    which are filled very differently from one package to another.
    :param dist_metadata: metadata of a distribution (`importlib.metadata.Distribution.metadata`)
    """
    expression = dist_metadata.get('License-Expression')
    if expression:
        return expression.strip()
    # Some packages put the whole license text in the "License" field.
    text = (dist_metadata.get('License') or '').strip()
    if text and '\n' not in text and len(text) <= 100 and text.upper() != 'UNKNOWN':
        return text
    classifiers = [
        classifier.split(' :: ')[-1]
        for classifier in dist_metadata.get_all('Classifier') or []
        if classifier.startswith('License :: ')
    ]
    return ', '.join(classifiers)


@functools.cache
def get_python_licenses() -> dict[str, str]:
    """
    Returns the licenses of the installed Python packages, by normalized name.
    They are not in the SBOM because uv does not export them.
    The result is cached: the installed packages do not change while the application runs
    (an upgrade restarts it).
    """
    licenses = {}
    for dist in metadata.distributions():
        name = normalize_name(dist.metadata['Name'] or '')
        # The first package found in the import path is the one which is imported.
        if name and name not in licenses:
            licenses[name] = get_metadata_license(dist.metadata)
    return licenses


def get_component_license(component: dict) -> str:
    """
    Returns the licenses of a SBOM component, separated by commas.
    """
    licenses = []
    for item in component.get('licenses', []):
        if item.get('expression'):
            licenses.append(item['expression'])
        elif item.get('license'):
            licenses.append(item['license'].get('id') or item['license'].get('name') or '')
    return ', '.join(lic for lic in licenses if lic)


def get_component_version(component: dict) -> str:
    """
    Returns the version of a SBOM component, or the version constraints of an
    external component (Debian package), as a readable string.
    """
    version = component.get('version')
    if version:
        # The version of a git submodule is its commit.
        return version[:12] if re.fullmatch(r'[0-9a-f]{40}', version) else version
    version_range = component.get('versionRange')
    if version_range:
        # For example "vers:deb/>=3.13|<3.14" -> ">= 3.13, < 3.14".
        constraints = version_range.split('/', 1)[-1].split('|')
        return ', '.join(re.sub(r'^([<>=!]+)', r'\1 ', constraint) for constraint in constraints)
    return ''


def get_component_kind(component: dict) -> str:
    """
    Returns the kind of a SBOM component (`PYTHON`, `VENDORED` or `DEBIAN`).
    """
    # The vendored components are identified by "gensbom" with a "vendored:" reference,
    # their purl can be of any type (for example the files of Sphinx).
    if component.get('bom-ref', '').startswith('vendored:'):
        return VENDORED
    purl = component.get('purl') or ''
    if purl.startswith('pkg:pypi/'):
        return PYTHON
    if purl.startswith('pkg:deb/'):
        return DEBIAN
    return VENDORED


def get_components(path: Path | str) -> dict[str, list[dict]] | None:
    """
    Returns the components listed in a SBOM file, by kind, sorted by name.
    Each component is a dict with the keys "name", "version", "license" and "bundled_in".
    The components bundled in another one are listed with the name of the component
    that includes them in "bundled_in".
    The licenses of the Python packages which are not in the SBOM are read from the
    metadata of the installed packages.
    Returns None if the SBOM file does not exist or cannot be read.
    :param path: path of the SBOM file (CycloneDX JSON format)
    """
    path = Path(path)
    if not path.is_file():
        return None
    try:
        sbom = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as err:
        logger.error('Failed to read the SBOM file "%s": %s', path, err)
        return None

    components = {PYTHON: [], VENDORED: [], DEBIAN: []}

    def add_components(items: list[dict], bundled_in: str | None = None):
        for component in items:
            kind = get_component_kind(component)
            license_name = get_component_license(component)
            if not license_name and kind == PYTHON:
                license_name = get_python_licenses().get(normalize_name(component['name']), '')
            components[kind].append(dict(
                name=component['name'],
                version=get_component_version(component),
                license=license_name,
                bundled_in=bundled_in,
            ))
            add_components(component.get('components', []), bundled_in=component['name'])

    add_components(sbom.get('components', []))
    for items in components.values():
        items.sort(key=lambda item: (item['name'].lower(), item['bundled_in'] or ''))
    return components
