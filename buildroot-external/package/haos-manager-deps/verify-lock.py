#!/usr/bin/env python3
"""Validate dependency metadata, optionally checking every downloaded archive."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import tarfile

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parent
ENVIRONMENT = {
    'python_version': '3.12', 'python_full_version': '3.12.15',
    'sys_platform': 'linux', 'os_name': 'posix', 'platform_machine': 'aarch64',
    'platform_python_implementation': 'CPython', 'implementation_name': 'cpython',
    'implementation_version': '3.12.15', 'extra': '',
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_requirements(requirements, versions):
    for text in requirements:
        requirement = Requirement(text)
        if requirement.marker and not requirement.marker.evaluate(ENVIRONMENT):
            continue
        name = canonicalize_name(requirement.name)
        require(name in versions, f'Unlocked dependency: {text}')
        require(versions[name] in requirement.specifier,
                f'Incompatible pin: {text}, locked {versions[name]}')


def check_metadata(directory=ROOT):
    python = json.loads((directory / 'python.lock.json').read_text())
    build = json.loads((directory / 'build.lock.json').read_text())
    assets = json.loads((directory / 'assets.lock.json').read_text())
    runtime = python['packages']
    build_packages = build['packages']
    versions = {canonicalize_name(p['name']): p['version'] for p in runtime}
    host_versions = {canonicalize_name(p['name']): p['version'] for p in build_packages}
    require(versions.get('aiohttp') == '3.14.5', 'aiohttp must remain 3.14.5')
    require(python['interpreter']['version'] == '3.12.15', 'Wrong Python version')
    require(python['install_directory'] == '/usr/lib/haos-manager-python',
            'Python installation must be private')
    require(build['buildroot_commit'] == python['buildroot_commit'],
            'Buildroot lock mismatch')
    require(len(versions) == len(runtime), 'Duplicate runtime distribution')
    require(len(host_versions) == len(build_packages), 'Duplicate build distribution')
    for package in runtime:
        check_requirements(package['runtime_requires'], versions)
        check_requirements(package['build_requires'], host_versions)
    common_mk = (directory / 'haos-manager-deps.mk').read_text()
    for package in build_packages:
        check_requirements(package['requires'], host_versions)
        prefix = package['package'].removeprefix('host-').upper().replace('-', '_')
        require(prefix + ':' + package['version'] in common_mk,
                f'Build version guard missing: {package["package"]}')
    for package in runtime + assets['packages']:
        name = package['package']
        path = directory.parent / name
        mk = (path / (name + '.mk')).read_text()
        hashes = (path / (name + '.hash')).read_text()
        prefix = name.upper().replace('-', '_')
        for suffix, value in [('VERSION', package['version']),
                              ('SITE', package['url'].rsplit('/', 1)[0])]:
            require(re.search(r'^' + prefix + '_' + suffix + ' = ' + re.escape(value) + r'$', mk, re.M),
                    f'{name}: {suffix} does not match lock')
        source = re.search(r'^' + prefix + r'_SOURCE = (.+)$', mk, re.M).group(1)
        source = source.replace('$(' + prefix + '_VERSION)', package['version'])
        require(source == package['filename'], f'{name}: source does not match lock')
        license_files = re.search(r'^' + prefix + r'_LICENSE_FILES = (.+)$', mk, re.M).group(1).split()
        require(set(license_files) == set(package['license_files']),
                f'{name}: license file set does not match lock')
        expected = {package['filename']: package['sha256'], **package['license_files']}
        actual = {n: h for h, n in re.findall(r'^sha256\s+([a-f0-9]{64})\s+(\S+)\s*$', hashes, re.M)}
        require(actual == expected, f'{name}: .hash does not match lock')
        if name.startswith('haos-manager-') and package in runtime:
            require(f'define {prefix}_INSTALL_TARGET_CMDS\n\t$(HAOS_MANAGER_PYTHON_INSTALL)\nendef' in mk,
                    f'{name}: default global installation is forbidden')
            require(prefix + '_INSTALL_STAGING = NO' in mk, f'{name}: global staging is forbidden')
            if package.get('native_modules'):
                modules = re.search(r'^' + prefix + r'_HAOS_NATIVE_MODULES = (.+)$', mk, re.M)
                require(modules and modules.group(1).split() == package['native_modules'],
                        f'{name}: native module gate does not match lock')
                require(prefix + '_HAOS_NATIVE = YES' in mk,
                        f'{name}: native wheel fallback must be rejected')
    for package in [python['interpreter']] + runtime + build_packages + assets['packages']:
        require(re.fullmatch('[a-f0-9]{64}', package['sha256']), 'Invalid source SHA256')
        require(package['license'] and package['license_files'], 'Missing license metadata')
        for value in package['license_files'].values():
            require(re.fullmatch('[a-f0-9]{64}', value), 'Invalid license SHA256')
    return python, build, assets


def check_archive(package, directory):
    path = directory / package['filename']
    require(path.is_file(), f'Missing archive: {path.name}')
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == package['sha256'],
            f'SHA256 mismatch: {path.name}')
    if 'npm_integrity' in package:
        integrity = 'sha512-' + base64.b64encode(hashlib.sha512(data).digest()).decode()
        require(integrity == package['npm_integrity'], f'npm integrity mismatch: {path.name}')
    with tarfile.open(path) as archive:
        members = archive.getmembers()
        prefix = members[0].name.split('/')[0] + '/'
        for name, expected in package['license_files'].items():
            content = archive.extractfile(prefix + name).read()
            require(hashlib.sha256(content).hexdigest() == expected,
                    f'License SHA256 mismatch: {path.name}:{name}')
        if 'assets' in package:
            metadata = json.loads(archive.extractfile(prefix + 'package.json').read())
            require(metadata['version'] == package['version'], f'npm version mismatch: {path.name}')
            for name in package['assets']:
                member = prefix + ('css/' if name.endswith('.css') else 'lib/') + name
                require(archive.getmember(member).size > 0, f'Empty asset: {member}')
                content = archive.extractfile(member).read()
                require(hashlib.sha256(content).hexdigest() == package['asset_sha256'][name],
                        f'Asset SHA256 mismatch: {member}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive-dir', type=Path)
    parser.add_argument('--scope', choices=['all', 'runtime', 'build', 'assets'], default='all')
    args = parser.parse_args()
    python, build, assets = check_metadata()
    print('Lock/make/hash consistency and Python 3.12 dependency constraints: PASS')
    if args.archive_dir:
        groups = {'runtime': [python['interpreter']] + python['packages'],
                  'build': build['packages'], 'assets': assets['packages']}
        selected = sum(groups.values(), []) if args.scope == 'all' else groups[args.scope]
        errors = []
        for package in selected:
            try:
                check_archive(package, args.archive_dir)
            except (ValueError, OSError, KeyError, tarfile.TarError) as error:
                errors.append(str(error))
        for error in errors:
            print('BLOCKED:', error)
        if errors:
            raise SystemExit(1)
        print(f'Archive and license SHA256 verification: PASS ({len(selected)} packages)')
    else:
        print('Archive verification NOT run; metadata checks are not a build or board test.')


if __name__ == '__main__':
    main()
