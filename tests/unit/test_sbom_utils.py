from email.message import Message
import json
import logging

import pytest

from django_web_utils import sbom_utils

SBOM = {
    'bomFormat': 'CycloneDX',
    'specVersion': '1.7',
    'components': [
        {'type': 'library', 'bom-ref': 'django', 'name': 'django', 'version': '6.1.3', 'purl': 'pkg:pypi/django@6.1.3'},
        {
            'type': 'library', 'bom-ref': 'unknown-python', 'name': 'not-installed-package', 'version': '1.0',
            'purl': 'pkg:pypi/not-installed-package@1.0',
        },
        {
            'type': 'library', 'bom-ref': 'licensed-python', 'name': 'licensed-package', 'version': '2.0',
            'purl': 'pkg:pypi/licensed-package@2.0', 'licenses': [{'license': {'name': 'Custom license'}}],
        },
        {
            'type': 'library', 'bom-ref': 'vendored:jsu', 'name': 'jsu',
            'version': '6b43cb9e3fd135645edd02c92d8c23be8ecd824f',
            'licenses': [{'expression': 'MIT'}],
            'components': [
                {
                    'type': 'library', 'bom-ref': 'vendored:tinymce', 'name': 'tinymce', 'version': '8.10.0',
                    'purl': 'pkg:npm/tinymce@8.10.0', 'licenses': [{'expression': 'GPL-2.0-or-later'}],
                },
            ],
        },
        {'type': 'library', 'bom-ref': 'vendored:lato', 'name': 'Lato', 'licenses': [{'license': {'id': 'OFL-1.1'}}]},
        {
            'type': 'library', 'bom-ref': 'vendored:docs', 'name': 'sphinx', 'version': '8.1.3',
            'purl': 'pkg:pypi/sphinx@8.1.3', 'licenses': [{'expression': 'BSD-2-Clause'}],
        },
        {'type': 'library', 'bom-ref': 'other', 'name': 'other', 'purl': 'pkg:generic/other'},
        {
            'type': 'library', 'bom-ref': 'debian:python3', 'name': 'python3', 'isExternal': True,
            'purl': 'pkg:deb/debian/python3?distro=debian-13', 'versionRange': 'vers:deb/>=3.13|<3.14',
        },
        {
            'type': 'library', 'bom-ref': 'debian:nginx', 'name': 'nginx', 'isExternal': True,
            # A Debian dependency without version constraint.
            'purl': 'pkg:deb/debian/nginx?distro=debian-13',
        },
    ],
}


@pytest.fixture
def sbom_path(tmp_path):
    path = tmp_path / 'sbom.cdx.json'
    path.write_text(json.dumps(SBOM))
    return path


def test_get_components(sbom_path):
    assert sbom_utils.get_components(sbom_path) == {
        sbom_utils.PYTHON: [
            # The license of an installed package is read from its metadata.
            {'name': 'django', 'version': '6.1.3', 'license': 'BSD-3-Clause', 'bundled_in': None},
            # The license given in the SBOM is used first.
            {'name': 'licensed-package', 'version': '2.0', 'license': 'Custom license', 'bundled_in': None},
            {'name': 'not-installed-package', 'version': '1.0', 'license': '', 'bundled_in': None},
        ],
        sbom_utils.VENDORED: [
            # The commit of a git submodule is shortened.
            {'name': 'jsu', 'version': '6b43cb9e3fd1', 'license': 'MIT', 'bundled_in': None},
            # Sorted without case.
            {'name': 'Lato', 'version': '', 'license': 'OFL-1.1', 'bundled_in': None},
            {'name': 'other', 'version': '', 'license': '', 'bundled_in': None},
            # A vendored component with a Python purl.
            {'name': 'sphinx', 'version': '8.1.3', 'license': 'BSD-2-Clause', 'bundled_in': None},
            {'name': 'tinymce', 'version': '8.10.0', 'license': 'GPL-2.0-or-later', 'bundled_in': 'jsu'},
        ],
        sbom_utils.DEBIAN: [
            {'name': 'nginx', 'version': '', 'license': '', 'bundled_in': None},
            {'name': 'python3', 'version': '>= 3.13, < 3.14', 'license': '', 'bundled_in': None},
        ],
    }


def test_get_components__str_path(sbom_path):
    assert sbom_utils.get_components(str(sbom_path)) == sbom_utils.get_components(sbom_path)


def test_get_components__missing(tmp_path):
    assert sbom_utils.get_components(tmp_path / 'missing.cdx.json') is None


def test_get_components__invalid(sbom_path, caplog):
    sbom_path.write_text('{')
    with caplog.at_level(logging.ERROR, logger='djwutils.sbom_utils'):
        assert sbom_utils.get_components(sbom_path) is None
    assert 'Failed to read the SBOM file' in caplog.text


def test_get_components__empty(sbom_path):
    sbom_path.write_text('{}')
    assert sbom_utils.get_components(sbom_path) == {
        sbom_utils.PYTHON: [],
        sbom_utils.VENDORED: [],
        sbom_utils.DEBIAN: [],
    }


@pytest.mark.parametrize('fields, expected', [
    pytest.param({'License-Expression': 'MIT', 'License': 'BSD'}, 'MIT', id='expression'),
    pytest.param({'License': 'Apache-2.0'}, 'Apache-2.0', id='license'),
    pytest.param(
        {
            'License': 'Copyright (c) 2014\nPermission is hereby granted',
            'Classifier': ['License :: OSI Approved :: MIT License'],
        },
        'MIT License',
        id='license text',
    ),
    pytest.param(
        {'License': 'UNKNOWN', 'Classifier': ['License :: OSI Approved :: ISC License (ISCL)']},
        'ISC License (ISCL)',
        id='unknown',
    ),
    pytest.param({}, '', id='none'),
])
def test_get_metadata_license(fields, expected):
    dist_metadata = Message()
    for key, value in fields.items():
        for item in value if isinstance(value, list) else [value]:
            dist_metadata[key] = item
    assert sbom_utils.get_metadata_license(dist_metadata) == expected


@pytest.mark.parametrize('name, expected', [
    pytest.param('Django', 'django', id='case'),
    pytest.param('django_web.utils', 'django-web-utils', id='separators'),
    pytest.param('a--_b', 'a-b', id='repeated separators'),
])
def test_normalize_name(name, expected):
    assert sbom_utils.normalize_name(name) == expected
