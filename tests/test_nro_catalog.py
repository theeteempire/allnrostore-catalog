import json
from pathlib import Path
import tempfile
import unittest

from scripts import build_catalog as catalog
from scripts.retired_sources import retired


class NroCatalogTest(unittest.TestCase):
    def test_retired_upstream_aliases(self):
        for url in ("https://github.com/NerdsMcGee/kaihen-ftpd-plugin/releases/download/v1/a.zip",
                    "https://github.com/OverkillLabs3/webmanager-nx2.git/"):
            self.assertTrue(retired(url))
        self.assertFalse(retired("https://github.com/OverkillLabs3/webmanager-nx2-standalone"))
        self.assertFalse(retired("https://github.com/amariscalc/NUPlay"))

    def test_reimport(self):
        with tempfile.TemporaryDirectory() as root:
            data = [{"name": "alias", "url": "https://github.com/OverkillLabs3/webmanager-nx2"},
                    {"name": "iz2s", "url": "https://github.com/byizmysh/IZ2S-Platform"}]
            Path(root, "import.json").write_text(json.dumps(data))
            self.assertEqual(["iz2s"], [item["name"] for item in catalog.load_entries(Path(root), "Community")])

    def test_archive_members(self):
        self.assertFalse(catalog.safe_member("plugin/module.nso"))
        self.assertTrue(catalog.safe_member("switch/app/app.nro"))
