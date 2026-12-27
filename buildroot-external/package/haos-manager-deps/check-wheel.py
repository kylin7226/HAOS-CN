#!/usr/bin/env python3
"""Reject interpreter mismatches and silently omitted native extensions."""

import argparse
from pathlib import Path, PurePosixPath
import struct
import zipfile


def check_wheel(path, native, machine, modules=()):
    with zipfile.ZipFile(path) as wheel:
        names = wheel.namelist()
        for name in names:
            parts = PurePosixPath(name).parts
            if name.startswith('/') or '..' in parts:
                raise ValueError(f'Unsafe wheel member: {name}')
        extensions = [name for name in names if name.endswith('.so')]
        if native and not extensions:
            raise ValueError(f'Native extensions missing: {path}')
        for module in modules:
            if not any(name.startswith(module + '.cpython-312-') for name in extensions):
                raise ValueError(f'Required extension missing: {module}')
        for name in extensions:
            data = wheel.read(name)
            if '.cpython-312-' not in name:
                raise ValueError(f'Unexpected Python ABI: {name}')
            if len(data) < 20 or data[:6] != b'\x7fELF\x02\x01':
                raise ValueError(f'Not a little-endian ELF64 extension: {name}')
            if struct.unpack_from('<H', data, 18)[0] != machine:
                raise ValueError(f'Wrong ELF machine: {name}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--native', action='store_true')
    parser.add_argument('--module', action='append', default=[])
    args = parser.parse_args()
    paths = list(args.directory.glob('*.whl'))
    if len(paths) != 1:
        parser.error(f'Expected exactly one wheel, found {len(paths)}')
    check_wheel(paths[0], args.native, 183, args.module)


if __name__ == '__main__':
    main()
