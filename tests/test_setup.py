"""Packaging checks. Never build an installer or modify the registry during unit tests."""
from pathlib import Path, PureWindowsPath
from tempfile import TemporaryDirectory
import sys
import unittest


@unittest.skipUnless(sys.version_info >= (3, 11), "Desktop builds use Python 3.12")
class InstallerTests(unittest.TestCase):
    def test_release_versions_match(self):
        import tomllib
        from desktop.make_setup import ROOT, version_labels
        version=tomllib.loads((ROOT/'pyproject.toml').read_text('utf8'))['project']['version']
        label,numeric=version_labels(version)
        source=(ROOT/'desktop/Main.cs').read_text('utf8')
        self.assertIn(f'AssemblyInformationalVersion("{label}")',source)
        for key in ('AssemblyVersion','AssemblyFileVersion'):
            self.assertIn(f'{key}("{numeric}")',source)
        for name in ('README.md','docs/release.md','docs/ja.md','docs/ko.md',
                     'docs/ru.md','docs/en.md','desktop/使用说明.txt'):
            self.assertIn(label,(ROOT/name).read_text('utf8'))
        tag=label.replace(' ','-')
        for name in ('README.md','docs/guide.md','docs/release.md','docs/development.md'):
            self.assertIn(tag,(ROOT/name).read_text('utf8'))

    def test_beta_builds_sort_before_stable_release(self):
        from desktop.make_setup import version_labels
        self.assertEqual(version_labels("1.0.0b1"),("v1.0.0 beta","1.0.0.1"))
        for version in ("1.0.0b0","1.0.0b65535","1.0.0 beta"):
            with self.assertRaises(ValueError):
                version_labels(version)
        builds=[version_labels(s)[1] for s in ("1.0.0b1","1.0.0b2","1.0.0")]
        self.assertEqual([int(v.split(".")[-1]) for v in builds],[1,2,65535])

    def test_release_asset_from_empty_folder(self):
        import hashlib
        from types import SimpleNamespace
        from unittest.mock import patch
        from desktop.release_assets import prepare
        data=b'fixture with pinned content'
        expected=hashlib.sha256(data).hexdigest()
        def download(args):
            target=Path(args[args.index('--output')+1])
            target.write_bytes(data)
            return SimpleNamespace(returncode=0)
        with TemporaryDirectory() as folder:
            path=Path(folder)/'models'/'test.onnx'
            item=(path,expected,('https://example.invalid/test.onnx',))
            with patch('desktop.release_assets.subprocess.run',side_effect=download) as client:
                prepare(item)
                self.assertEqual(path.read_bytes(),data)
                prepare(item)
                client.assert_called_once()
                path.write_bytes(b'incorrect')
                with self.assertRaises(ValueError):
                    prepare(item)
                client.assert_called_once()
            path.unlink()
            with patch('desktop.release_assets.subprocess.run',side_effect=download), patch('desktop.release_assets.time.sleep'):
                with self.assertRaises(RuntimeError):
                    prepare((path,'0'*64,item[2]))
                self.assertFalse(path.exists())

    def test_pdfium_includes_nested_licenses_and_checks_binary(self):
        import base64
        import hashlib
        from importlib.metadata import PackagePath
        from types import SimpleNamespace
        from desktop.make_setup import pdfium_notices
        with TemporaryDirectory() as folder:
            root = Path(folder)
            dll = PackagePath("pypdfium2_raw/pdfium.dll")
            (root / dll).parent.mkdir()
            (root / dll).write_bytes(b"fixture")
            packaged = root / "packaged.dll"
            packaged.write_bytes(b"fixture")
            names = ["LICENSES/Apache-2.0.txt", "LICENSES/BSD-3-Clause.txt",
                     "data/windows_x64/BUILD_LICENSES/pdfium.txt",
                     "data/windows_x64/BUILD_LICENSES/pdfium-binaries.txt",
                     "data/windows_x64/BUILD_LICENSES/icu.txt"]
            files = [dll]
            for name in names:
                p = PackagePath("pypdfium2-x.dist-info/licenses/" + name)
                (root / p).parent.mkdir(parents=True, exist_ok=True)
                (root / p).write_bytes(name.encode())
                value = base64.urlsafe_b64encode(hashlib.sha256(name.encode()).digest()).decode().rstrip("=")
                p.hash = SimpleNamespace(mode="sha256", value=value)
                files.append(p)
            dist = SimpleNamespace(files=files, locate_file=lambda p: root / p)
            actual = pdfium_notices(dist, packaged)
            self.assertEqual({k.as_posix() for k in actual}, set(names))
            packaged.write_bytes(b"other")
            with self.assertRaises(ValueError):
                pdfium_notices(dist, packaged)
            packaged.write_bytes(b"fixture")
            (root / files[-1]).write_bytes(b"altered")
            with self.assertRaises(ValueError):
                pdfium_notices(dist, packaged)
            dist.files = files[:-2]
            with self.assertRaises(ValueError):
                pdfium_notices(dist, packaged)

    def test_notice_spelling_and_non_license_data(self):
        from desktop.make_setup import is_notice
        self.assertTrue(is_notice("LICENCE"))
        self.assertTrue(is_notice("LICENSE_GEOS"))
        self.assertTrue(is_notice("ThirdPartyNotices.txt"))
        self.assertFalse(is_notice("haarcascade_license_plate_rus_16stages.xml"))

    def test_cpu_installer_excludes_optional_video_and_directml(self):
        from desktop.make_setup import verify_release_files, video_plugin
        self.assertTrue(video_plugin('opencv_videoio_ffmpeg4110_64.dll'))
        self.assertFalse(video_plugin('cv2.pyd'))
        for name in ('DirectML.dll', 'opencv_videoio_ffmpeg4110_64.dll'):
            with self.assertRaisesRegex(ValueError, "Unexpected runtime"):
                verify_release_files({PureWindowsPath("lib", name): Path(name)})

    def test_manifest_names(self):
        from desktop.make_setup import checked_name
        self.assertEqual(checked_name("女娲.exe").name, "女娲.exe")
        for bad in ("", ".", "../a", r"runtime\..\secret", "C:relative", r"C:\user",
                    r"\\server\shared", r"\absolute", "$TEMP", "a\nb", "*", "a?b", 'a"b'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                checked_name(bad)

    def test_uninstall_only_lists_packaged_files(self):
        from desktop.make_setup import instructions
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            files = {PureWindowsPath(rel): folder / rel for rel in (
                "女娲.exe", "PaperWordUI.dll", "PaperWordEngine/_internal/models/a.onnx",
                "PaperWordEngine/PaperWordEngine.exe")}
            instructions(files, folder)
            remove = (folder / "remove.nsh").read_text("utf-8-sig").splitlines()
            install = (folder / "install.nsh").read_text("utf-8-sig")
            self.assertEqual(install.count("File "), len(files))
            self.assertEqual(set(line for line in remove if line.startswith("Delete ")),
                             {f'Delete "$INSTDIR\\{key}"' for key in files})
            self.assertEqual(remove[-1], r'RMDir "$INSTDIR\PaperWordEngine"')
            self.assertNotIn("/r", "\n".join(remove).lower())
            self.assertNotIn("*", "\n".join(remove))

    def test_documentation_uses_current_setup_name(self):
        from desktop.make_setup import OUTPUT, ROOT
        for page in ("README", "docs/en", "docs/ja", "docs/ru", "docs/ko", "docs/guide", "docs/development"):
            with self.subTest(page=page):
                self.assertIn(OUTPUT.name, (ROOT / (page + ".md")).read_text("utf-8"))
