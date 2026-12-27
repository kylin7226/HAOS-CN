"""Offline dependency-package regression tests; not cross-build evidence."""

import importlib.util
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parent


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wheel_checker = load('haos_manager_check_wheel', 'check-wheel.py')
lock_checker = load('haos_manager_verify_lock', 'verify-lock.py')


class DependencyLockTests(unittest.TestCase):
    def test_lock_make_hash_consistency(self):
        lock_checker.check_metadata()

    def test_runtime_pins_satisfy_python312_requirements(self):
        lock = json.loads((ROOT / 'python.lock.json').read_text())
        versions = {lock_checker.canonicalize_name(p['name']): p['version'] for p in lock['packages']}
        self.assertEqual(len(versions), 10)
        for package in lock['packages']:
            lock_checker.check_requirements(package['runtime_requires'], versions)

    def test_old_global_packages_rejected(self):
        for name, old, requirement in [('aiosignal', '1.3.2', 'aiosignal>=1.4.0'),
                                       ('yarl', '1.20.1', 'yarl>=1.25.1,<2.0')]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                lock_checker.check_requirements([requirement], {name: old})

    def test_missing_transitive_dependency_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Unlocked dependency'):
            lock_checker.check_requirements(['idna>=2.0'], {})

    def test_unselected_python_version_marker(self):
        lock_checker.check_requirements(["async-timeout>=4; python_version < '3.11'"], {})

    def test_all_installer_schemes_private(self):
        text = (ROOT / 'haos-manager-deps.mk').read_text()
        for scheme in ['purelib', 'platlib', 'headers', 'scripts', 'data']:
            self.assertIn(f'--{scheme}=$(HAOS_MANAGER_PYTHON_DIR)', text)
        self.assertNotIn('$(PKG_PYTHON_PEP517_INSTALL_TARGET_CMD)', text)
        self.assertNotIn('$(STAGING_DIR)', text)


class NativeWheelTests(unittest.TestCase):
    @staticmethod
    def elf(machine=183):
        data = bytearray(64)
        data[:6] = b'\x7fELF\x02\x01'
        struct.pack_into('<H', data, 18, machine)
        return bytes(data)

    def check(self, members, native=True, modules=()):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'example.whl'
            with zipfile.ZipFile(path, 'w') as archive:
                for name, data in members.items():
                    archive.writestr(name, data)
            wheel_checker.check_wheel(path, native, 183, modules)

    def test_aarch64_python312_native_wheel(self):
        self.check({'example/_native.cpython-312-aarch64-linux-gnu.so': self.elf()},
                   modules=['example/_native'])

    def test_pure_python_dependency(self):
        self.check({'example/__init__.py': b''}, native=False)

    def test_silent_native_fallback_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Native extensions missing'):
            self.check({'example/__init__.py': b''})

    def test_wrong_architecture_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Wrong ELF machine'):
            self.check({'example/_native.cpython-312-aarch64-linux-gnu.so': self.elf(62)})

    def test_wrong_python_abi_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Unexpected Python ABI'):
            self.check({'example/_native.cpython-313-aarch64-linux-gnu.so': self.elf()})

    def test_missing_one_required_native_module_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Required extension missing'):
            self.check({'example/_one.cpython-312-aarch64-linux-gnu.so': self.elf()},
                       modules=['example/_one', 'example/_two'])

    def test_non_elf_extension_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Not a little-endian ELF64'):
            self.check({'example/_native.cpython-312-aarch64-linux-gnu.so': b'not-elf'})

    def test_path_traversal_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Unsafe wheel member'):
            self.check({'../global.py': b''}, native=False)


if __name__ == '__main__':
    unittest.main()
